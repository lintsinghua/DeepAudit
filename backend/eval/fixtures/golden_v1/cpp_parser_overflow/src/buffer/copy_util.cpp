#include "copy_util.h"
#include <cstdlib>
#include <cstring>

namespace buffer {

uint8_t* copy_packet_payload(const uint8_t* src, uint32_t payload_len, uint32_t footer_len) {
    uint32_t alloc_size = payload_len + footer_len;
    uint8_t* buf = static_cast<uint8_t*>(std::malloc(alloc_size));
    if (!buf) {
        return nullptr;
    }
    std::memcpy(buf, src, payload_len);
    return buf;
}

bool copy_bounded_safe(const uint8_t* src, size_t src_len, uint8_t* dst, size_t dst_cap) {
    if (!src || !dst || src_len > dst_cap) {
        return false;
    }
    std::memcpy(dst, src, src_len);
    return true;
}

} // namespace buffer
