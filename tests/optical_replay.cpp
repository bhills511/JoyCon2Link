// Build with C++20 and the patched Lichii src directory on the include path.
#include <cassert>
#include <chrono>
#include "common/joycon2link_optical.h"

using namespace Common::JoyCon2LinkOptical;

void Send(std::uint16_t x, bool contact, std::uint16_t y = 0) {
    std::array<std::uint8_t, 12> packet{
        'J', '2', 'L', 'M', 1, 1, static_cast<std::uint8_t>(contact), 0,
        static_cast<std::uint8_t>(x), static_cast<std::uint8_t>(x >> 8),
        static_cast<std::uint8_t>(y), static_cast<std::uint8_t>(y >> 8)};
    const bool accepted = Receive(packet);
    assert(accepted);
}

Movement Publish(std::uint64_t& cursor) {
    const auto sample = Read(1, cursor);
    assert(sample);
    cursor = sample->sequence;
    return *sample;
}

int main() {
    using namespace std::chrono_literals;
    std::uint64_t cursor{};
    Send(100, true);
    assert(Publish(cursor).dx == 0);
    auto other_session = cursor;
    Send(100, true);
    Send(100, false);
    Send(1000, true);
    Send(1015, true);
    // Emulate a delayed guest without wall-clock sleeps.
    for (auto& sample : samples[1]) {
        sample.received -= 45ms;
    }
    // A skipped publication must not consume a pending lift.
    const auto peek = Read(1, cursor);
    assert(peek && !peek->on_surface && peek->age_us >= 45000);
    assert(Publish(cursor).sequence == peek->sequence);
    const auto landed = Publish(cursor);
    assert(landed.on_surface && landed.transition && landed.dx == 0);
    assert(Publish(cursor).dx == 15);
    assert(Publish(cursor).dx == 0);
    assert(!Publish(other_session).on_surface);
    assert(!Read(0, 0));

    // Two pushes on Y with the return stroke airborne.
    for (int i = 0; i < 2; ++i) {
        Send(1015, true, 50);
        Send(1015, true, 180);
        Send(1015, false, 180);
        Send(1015, false, 0);
        Send(1015, true, 0);
    }
    for (int i = 0; i < 2; ++i) {
        const auto kick = Publish(cursor);
        assert(kick.dy == 180 && kick.dx == 0);
        assert(!Publish(cursor).on_surface);
        const auto land = Publish(cursor);
        assert(land.on_surface && land.dy == 0);
    }

    Clear(1);
    Send(65534, true);
    assert(Publish(cursor).dx == 0);
    Send(1, true);
    Send(2, true);
    Send(65534, true);
    assert(Publish(cursor).dx == 4);
    assert(Publish(cursor).dx == -4);
    for (int i = 0; i < 80; ++i) {
        Send(i, true);
    }
    assert(Publish(cursor).dx == 0);
    samples[1].back().received -= 120ms;
    assert(!Read(1, cursor));
    Send(4000, true);
    assert(Publish(cursor).dx == 0);
    Request(1);
    assert(Requested() == 2);
    requested[1] -= 200ms;
    assert(!Requested());
}
