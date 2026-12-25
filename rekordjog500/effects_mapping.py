"""DDJ-SX effects and the Inpulse guide and browser lamps."""

# Hercules FX notes paired with normal and SHIFT DDJ-SX addresses.
FX_BUTTONS = {
    0x14: ((0x94, 0x47), (0x94, 0x63)),  # Unit 1 slot 1: on / select
    0x15: ((0x95, 0x47), (0x95, 0x63)),  # Unit 2 slot 1: on / select
    0x16: ((0x96, 0x4C), (0x96, 0x4D)),  # Unit 1: assign deck 1 / 2
    0x17: ((0x96, 0x51), (0x96, 0x50)),  # Unit 2: assign deck 2 / 1
}
FX_LEDS = {
    target: (0x90 if layer == 0 else 0x93, button)
    for button, targets in FX_BUTTONS.items()
    for layer, target in enumerate(targets)
}

# The Mixxx Inpulse 500 mapping uses note 05 with values 05 (blue) and 10 (green).
BROWSER_LIGHT_ON = (0x90, 0x05, 0x05)
BROWSER_LIGHT_OFF = (0x90, 0x05, 0)
BROWSER_LIGHT_LOADED = (0x90, 0x05, 0x10)
BROWSER_PULSE_SECONDS = 1.2
BROWSER_LOAD_ACK_SECONDS = 2.
BROWSER_LEDS = {
    "mixxx": (BROWSER_LIGHT_ON, BROWSER_LIGHT_LOADED, BROWSER_LIGHT_OFF),
    "hercules": ((0x90, 0x04, 0x02), (0x90, 0x04, 0x07), (0x90, 0x04, 0x00)),
}
# Hercules page-08: 90 04 0C = Red. The Mixxx variant has no documented red.
BROWSER_RED = {"hercules": (0x90, 0x04, 0x0C)}
# The Guide button (input 90 01) belongs to the device: it shows and hides the guide lamps by itself.
# The bridge never sends 90 01; it only notices the press to resend the lamps.
GUIDE_SWITCH = (0x90, 0x01)
TEMPO_LED_NOTES = {0x34: 0x1E, 0x37: 0x1F}


class BrowserLight:
    """Show a pulse for a rising indicator or an acknowledged controller load."""

    def __init__(self, protocol="mixxx"):
        self.loaded = [False, False]
        self.requested = [None, None]
        self.deadline = None
        self.blue, self.green, self.off = BROWSER_LEDS[protocol]

    def request(self, deck, now):
        self.requested[deck] = now

    def receive(self, deck, loaded, now):
        rising = loaded and not self.loaded[deck]
        self.loaded[deck] = loaded
        if not loaded:
            return None
        requested = self.requested[deck]
        self.requested[deck] = None
        if not rising and (requested is None or not 0 <= now - requested <= BROWSER_LOAD_ACK_SECONDS):
            return None
        self.deadline = now + BROWSER_PULSE_SECONDS
        return self.green

    def flush(self, now):
        if self.deadline is None or now < self.deadline:
            return None
        self.deadline = None
        return self.blue
