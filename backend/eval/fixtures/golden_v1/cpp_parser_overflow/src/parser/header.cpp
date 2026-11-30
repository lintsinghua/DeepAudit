#include "header.h"
#include "../buffer/copy_util.h"
#include <cstdlib>
#include <cstring>

namespace parser {

int parse_frame(const uint8_t* raw_bytes, size_t raw_size) {
    uint32_t payload_len = 0;
    uint32_t footer_len = 0;
    std::memcpy(&payload_len, raw_bytes, sizeof(uint32_t));
    std::memcpy(&footer_len, raw_bytes + 4, sizeof(uint32_t));

    if (payload_len > raw_size - 8) {
        return -1;
    }
    uint8_t* out = buffer::copy_packet_payload(raw_bytes + 8, payload_len, footer_len);
    if (!out) {
        return -2;
    }
    std::free(out);
    return 0;
}

} // namespace parser
