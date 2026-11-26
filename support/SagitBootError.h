// SPDX-License-Identifier: BSD-2-Clause
// Private read-only failure-report ABI. No persistent firmware variable writes.
#pragma once
#define SAGIT_BOOT_ERROR_GUID {0xd790c567,0x59aa,0x48b2,{0x9b,0x13,0x65,0x36,0xf9,0x11,0x04,0x05}}
#define SAGIT_BOOT_ERROR_MAGIC 0x31474f4c424d3653ULL
#define SAGIT_BOOT_ERROR_BYTES 8192
typedef struct {
  UINT64 Magic;
  UINT64 Status;
  UINT32 Size;
  UINT32 Reserved;
  CHAR8 Text[SAGIT_BOOT_ERROR_BYTES];
} SAGIT_BOOT_ERROR;
