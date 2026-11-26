// Discover the paired APFS container while EFI still owns the UFS controller.
// Included by ufs_handoff.c after the UFS register and cache helpers.
#include <Protocol/DevicePath.h>
#include <Protocol/PartitionInfo.h>
#include "sagit_apfs_target.h"

static int same_bytes(const void *left, const void *right, unsigned size) {
    const uint8_t *a = left, *b = right;
    for (unsigned i = 0; i < size; ++i)
        if (a[i] != b[i]) return 0;
    return 1;
}

static int paired_apfs_header(const void *block) {
    const uint8_t *bytes = block;
    uint32_t block_size;
    uint64_t block_count;
    static const uint8_t uuid[] = SAGIT_APFS_UUID;
    memcpy(&block_size, bytes + 36, sizeof(block_size));
    memcpy(&block_count, bytes + 40, sizeof(block_count));
    return same_bytes(bytes + 32, "NXSB", 4) && block_size == 4096 &&
        block_count == SAGIT_APFS_BLOCKS && same_bytes(bytes + 72, uuid, sizeof(uuid));
}

static int read_storage_block(EFI_BLOCK_IO_PROTOCOL *disk, uint64_t lba, void *buffer) {
    if (!disk || !disk->Media || !disk->Media->MediaPresent || disk->Media->BlockSize != 4096 ||
        lba > disk->Media->LastBlock) return -1;
    UINT32 alignment = disk->Media->IoAlign;
    if (alignment > 1 && ((alignment & (alignment - 1)) || ((uintptr_t)buffer & (alignment - 1))))
        return -1;
    return EFI_ERROR(disk->ReadBlocks(disk, disk->Media->MediaId, lba, 4096, buffer)) ? -1 : 0;
}

static EFI_BLOCK_IO_PROTOCOL *find_apfs_parent(EFI_BOOT_SERVICES *bs, EFI_HANDLE child,
        const EFI_PARTITION_ENTRY *partition) {
    EFI_GUID path_guid = EFI_DEVICE_PATH_PROTOCOL_GUID;
    EFI_GUID block_guid = EFI_BLOCK_IO_PROTOCOL_GUID;
    EFI_DEVICE_PATH_PROTOCOL *path = NULL;
    EFI_HANDLE handle = NULL;
    EFI_BLOCK_IO_PROTOCOL *disk = NULL;
    // Resolve the disk using the path prefix immediately before the HD node.
    uint8_t prefix[1024];
    unsigned length = 0;
    if (EFI_ERROR(bs->HandleProtocol(child, &path_guid, (void **)&path)) || !path)
        return NULL;
    for (;;) {
        const EFI_DEVICE_PATH_PROTOCOL *node = (const void *)((const uint8_t *)path + length);
        unsigned size = node->Length[0] | ((unsigned)node->Length[1] << 8);
        if (size < sizeof(*node) || size > sizeof(prefix) - length || node->Type == END_DEVICE_PATH_TYPE)
            return NULL;
        if (node->Type == MEDIA_DEVICE_PATH && node->SubType == MEDIA_HARDDRIVE_DP) {
            if (size != sizeof(HARDDRIVE_DEVICE_PATH)) return NULL;
            const HARDDRIVE_DEVICE_PATH *hd = (const void *)node;
            const EFI_DEVICE_PATH_PROTOCOL *end = (const void *)((const uint8_t *)node + size);
            if (end->Type != END_DEVICE_PATH_TYPE || end->SubType != END_ENTIRE_DEVICE_PATH_SUBTYPE ||
                end->Length[0] != sizeof(*end) || end->Length[1] ||
                hd->MBRType != MBR_TYPE_EFI_PARTITION_TABLE_HEADER || hd->SignatureType != SIGNATURE_TYPE_GUID ||
                hd->PartitionStart != partition->StartingLBA ||
                hd->PartitionSize != partition->EndingLBA - partition->StartingLBA + 1 ||
                !same_bytes(hd->Signature, &partition->UniquePartitionGUID, sizeof(EFI_GUID))) return NULL;
            memcpy(prefix, path, length);
            memcpy(prefix + length, end, sizeof(*end));
            break;
        }
        length += size;
        if (length > sizeof(prefix) - sizeof(EFI_DEVICE_PATH_PROTOCOL)) return NULL;
    }
    EFI_DEVICE_PATH_PROTOCOL *remaining = (void *)prefix;
    if (EFI_ERROR(bs->LocateDevicePath(&block_guid, &remaining, &handle)) ||
        remaining != (void *)(prefix + length) || handle == child ||
        EFI_ERROR(bs->HandleProtocol(handle, &block_guid, (void **)&disk)) ||
        !disk || !disk->Media || disk->Media->LogicalPartition ||
        partition->EndingLBA > disk->Media->LastBlock) return NULL;
    return disk;
}

static EFI_BLOCK_IO_PROTOCOL *find_apfs_root(EFI_BOOT_SERVICES *bs, void *buffer) {
    static const EFI_GUID apfs_guid = {0x7c3457ef,0,0x11aa,{0xaa,0x11,0,0x30,0x65,0x43,0xec,0xac}};
    static const CHAR16 root_name[] = L"ios-apfs";
    EFI_GUID part_guid = EFI_PARTITION_INFO_PROTOCOL_GUID;
    EFI_GUID block_guid = EFI_BLOCK_IO_PROTOCOL_GUID;
    EFI_HANDLE *handles = NULL;
    UINTN count = 0;
    EFI_BLOCK_IO_PROTOCOL *selected = NULL;
    if (EFI_ERROR(bs->LocateHandleBuffer(ByProtocol, &part_guid, NULL, &count, &handles)))
        return NULL;
    for (UINTN i = 0; i < count; ++i) {
        EFI_PARTITION_INFO_PROTOCOL *info = NULL;
        EFI_BLOCK_IO_PROTOCOL *child = NULL;
        if (EFI_ERROR(bs->HandleProtocol(handles[i], &part_guid, (void **)&info)) || !info ||
            info->Type != PARTITION_TYPE_GPT) continue;
        const EFI_PARTITION_ENTRY *part = &info->Info.Gpt;
        if (!same_bytes(&part->PartitionTypeGUID, &apfs_guid, sizeof(apfs_guid)) ||
            !same_bytes(part->PartitionName, root_name, sizeof(root_name)) ||
            !part->StartingLBA || part->EndingLBA < part->StartingLBA ||
            part->EndingLBA - part->StartingLBA < SAGIT_APFS_BLOCKS - 1) continue;
        if (EFI_ERROR(bs->HandleProtocol(handles[i], &block_guid, (void **)&child)) ||
            !child || !child->Media || !child->Media->LogicalPartition ||
            child->Media->LastBlock != part->EndingLBA - part->StartingLBA ||
            read_storage_block(child, 0, buffer) || !paired_apfs_header(buffer)) continue;
        EFI_BLOCK_IO_PROTOCOL *disk = find_apfs_parent(bs, handles[i], part);
        if (!disk) continue;
        if (selected) {
            bridge_puts("[UFS handoff] multiple copies of paired iOS APFS container\n");
            selected = NULL;
            break;
        }
        selected = disk;
        apfs_lba = part->StartingLBA;
    }
    bs->FreePool(handles);
    if (!selected) bridge_puts("[UFS handoff] paired ios-apfs container missing or ambiguous\n");
    return selected;
}

static int read_firmware_lun(void) {
    uint64_t address = rd(0x1da4050) | ((uint64_t)rd(0x1da4054) << 32);
    if (address < 0x80000000 || address > 0x1fffffc00ULL || (address & 1023)) return -1;
    struct transfer *transfers = (void *)(uintptr_t)address;
    cache(transfers, 1024, 1);
    int selected = -1;
    for (unsigned slot = 0; slot < 32; ++slot) {
        uint64_t cmd = transfers[slot].command;
        if (transfers[slot].ocs != 0 || cmd < 0x80000000 || cmd > 0x1fffffe00ULL ||
            (cmd & 127) || transfers[slot].prd_length != 1 || transfers[slot].prd_offset > 1023) continue;
        unsigned char *packet = (void *)(uintptr_t)cmd;
        cache(packet, 512, 1);
        if (packet[0] != 1 || packet[2] > 7) continue;
        static const uint8_t read10_gpt[] = {0x28,0,0,0,0,1,0,0,1};
        static const uint8_t read16_gpt[] = {0x88,0,0,0,0,0,0,0,0,1,0,0,0,1};
        if (!same_bytes(packet+16, read10_gpt, sizeof(read10_gpt)) &&
            !same_bytes(packet+16, read16_gpt, sizeof(read16_gpt))) continue;
        unsigned offset = transfers[slot].prd_offset * 4;
        if (cmd + offset + 16 > 0x200000000ULL) continue;
        cache(packet + offset, 16, 1);
        uint64_t dma_buffer;
        memcpy(&dma_buffer, packet + offset, sizeof(dma_buffer));
        if (dma_buffer != (uintptr_t)(area + 16384)) continue;
        if (selected >= 0 && selected != packet[2]) return -1;
        selected = packet[2];
    }
    if (selected < 0) return -1;
    lun = (unsigned)selected;
    return 0;
}
