/* minimal stand-in: the plugin API only passes these as pointers */
#pragma once
#include <stdint.h>
typedef struct _GArray { char *data; unsigned len; } GArray;
typedef struct _GByteArray { uint8_t *data; unsigned len; } GByteArray;
