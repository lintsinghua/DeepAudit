#pragma once
#include <cstdint>
#include <cstddef>

namespace parser {
int parse_frame(const uint8_t* raw_bytes, size_t raw_size);
}
