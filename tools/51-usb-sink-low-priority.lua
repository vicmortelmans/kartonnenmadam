-- Kartonnen Madam: the USB audio adapter's playback side is unused.
-- Keep the Pi's 3.5 mm jack (bcm2835 Headphones) as the default sink across
-- reboots, regardless of the platform node name, by giving the USB sink a low
-- session priority.  Install as:
--   ~/.config/wireplumber/main.lua.d/51-usb-sink-low-priority.lua
-- (WirePlumber 0.4.x on Raspberry Pi OS bookworm.)

alsa_monitor.rules = alsa_monitor.rules or {}

table.insert(alsa_monitor.rules, {
  matches = {
    { { "node.name", "matches", "alsa_output.usb-*" } },
  },
  apply_properties = {
    ["priority.session"] = 100,
  },
})
