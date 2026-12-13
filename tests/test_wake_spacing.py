from joycon2link.ble.radio import WakeSpacing


def test_spacing():
    left, right = "AA:BB:CC:DD:EE:01/P", "AA:BB:CC:DD:EE:02/P"
    for first, second in [(left, right), (right, left)]:
        spacing = WakeSpacing()
        assert spacing.delay(first, 100) == 0
        spacing.opened(first, 100)
        assert spacing.delay(first, 100.25) == 0
        assert spacing.delay(first[:-2], 100.25) == 0
        assert spacing.delay(second, 100.25) == 3
        assert spacing.delay(second, 103.25) == 0
        assert spacing.delay(second, 100000) == 0
        spacing.opened(second, 104)
        assert spacing.delay(first, 105) == 2.25
