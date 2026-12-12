"""When a remembered controller comes back.

The machine does not open a radio. Callers (the HID watcher and the Joy-Con
2 guard) ask `due` and then connect, send init, and report the result.
Backoff matches the toml reconnect delays.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from joycon2link.config import reconnect_delay


@dataclass
class Link:
    ident: str
    phase: str = "paired"  # paired | connecting | online | waiting
    attempt: int = 0
    next_try: float = 0.0
    needs_init: bool = True
    slot: int | None = None
    mode: str = "dual"


@dataclass
class ReconnectMachine:
    initial_s: float = 1.0
    max_s: float = 15.0
    devices: dict[str, Link] = field(default_factory=dict)

    def remember(self, ident: str, *, mode: str = "dual", slot: int | None = None) -> Link:
        link = self.devices.get(ident)
        if link is None:
            link = Link(ident)
            self.devices[ident] = link
        link.mode = mode
        link.slot = slot
        return link

    def note_online(self, ident: str) -> Link:
        link = self.remember(ident)
        link.phase = "online"
        link.attempt = 0
        link.needs_init = True
        return link

    def note_init(self, ident: str) -> None:
        link = self.remember(ident)
        link.needs_init = False
        link.phase = "online"

    def note_drop(self, ident: str, now: float) -> Link:
        link = self.remember(ident)
        link.phase = "waiting"
        link.needs_init = True
        link.next_try = now + reconnect_delay(link.attempt, self.initial_s, self.max_s)
        link.attempt += 1
        return link

    def note_failed(self, ident: str, now: float) -> Link:
        """A connect attempt did not open. Stay in the backoff."""

        return self.note_drop(ident, now)

    def due(self, now: float) -> list[str]:
        ready: list[str] = []
        for ident, link in self.devices.items():
            if link.phase == "paired" and now >= link.next_try:
                link.phase = "connecting"
                ready.append(ident)
            elif link.phase == "waiting" and now >= link.next_try:
                link.phase = "connecting"
                ready.append(ident)
        return ready

    def state(self, ident: str) -> str:
        link = self.devices.get(ident)
        if link is None:
            return "down"
        if link.phase == "online" and link.needs_init:
            return "init"
        if link.phase == "waiting":
            return f"reconnecting ({link.attempt})"
        return link.phase


def classify_connect_error(message: str) -> str:
    """Direct-connect failures that will not see a SYNC press.

    `UNKNOWN_CONNECTION_IDENTIFIER` means the radio is retrying a handle the
    controller has already dropped. Scanning has to resume so the next
    connectable advert, including a SYNC wake, can open a new link.
    """

    folded = " ".join(str(message).upper().replace("_", " ").split())
    if "UNKNOWN CONNECTION IDENTIFIER" in folded:
        return "stale_identifier"
    return "retry"


@dataclass
class SilenceWatch:
    """Notice a link that is still open but has stopped carrying reports.

    A Joy-Con that sleeps can leave the ACL handle alive: the radio sees no
    disconnection, the pads go quiet, and nothing reconnects because nothing
    looks broken. This counts the seconds since the last report so the session
    can tear the link down and let the scanner open a fresh one.
    """

    limit_s: float = 5.0
    last: float = 0.0

    def feed(self, now: float) -> None:
        self.last = now

    def expired(self, now: float) -> bool:
        return now - self.last >= max(0.5, float(self.limit_s))

    def idle(self, now: float) -> float:
        return max(0.0, now - self.last)
