#pragma once
#include <cstdint>
#include <cstddef>

namespace buffer {
uint8_t* copy_packet_payload(const uint8_t* src, uint32_t payload_len, uint32_t footer_len);
bool copy_bounded_safe(const uint8_t* src, size_t src_len, uint8_t* dst, size_t dst_cap);
}
