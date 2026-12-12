// Build with C++20 and the patched Lichii src directory on the include path.
#include "common/joycon2link_optical.h"
#include <cassert>
#include <thread>

int main() {
    using namespace Common::JoyCon2LinkOptical;
    auto send = [](std::uint16_t x, bool contact) {
        std::array<std::uint8_t, 12> packet{'J','2','L','M',1,1,
            static_cast<std::uint8_t>(contact),0,static_cast<std::uint8_t>(x),
            static_cast<std::uint8_t>(x >> 8),0,0};
        assert(Receive(packet));
    };
    std::uint64_t cursor{};
    send(65534, true);
    auto first = Read(1, &cursor);
    send(1, true);
    send(2, true);
    send(2, false);
    send(600, true);
    assert(Delta(first->x, Read(1, &cursor)->x) == 4);
    assert(!Read(1, &cursor)->on_surface);
    assert(Read(1, &cursor)->x == 600);
    assert(!Read(0));
    Request(1);
    assert(Requested() == 2);
    std::this_thread::sleep_for(std::chrono::milliseconds(190));
    assert(!Read(1, &cursor) && !Requested());
}
