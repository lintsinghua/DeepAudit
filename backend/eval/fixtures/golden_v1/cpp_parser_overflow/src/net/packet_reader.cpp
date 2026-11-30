#include <cstdint>
#include <cstddef>
#include "../parser/header.h"

namespace net {

int handle_incoming_frame(const uint8_t* raw_bytes, size_t raw_size) {
    if (raw_bytes == nullptr || raw_size < 8) {
        return -1;
    }
    return parser::parse_frame(raw_bytes, raw_size);
}

} // namespace net
