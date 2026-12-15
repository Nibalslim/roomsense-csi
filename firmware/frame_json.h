#pragma once

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

// The original ESP32 reports 64 [imaginary, real] pairs for a 20 MHz LLTF.
constexpr size_t LLTF_BYTES = 128;
constexpr size_t SKIP_BYTES = 4;
constexpr size_t UDP_PAYLOAD_LIMIT = 1460;  // Arduino-ESP32 2.0.17 WiFiUDP

struct Capture {
  int64_t timeUs;
  int rssi;
  int8_t iq[LLTF_BYTES - SKIP_BYTES];
};

// Return zero instead of emitting partial JSON or more than one datagram.
inline size_t encodeFrame(const Capture& frame, char* out, size_t capacity, const char* deviceId) {
  const char* allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-";
  if (!deviceId || !*deviceId || strlen(deviceId) > 32 ||
      strspn(deviceId, allowed) != strlen(deviceId)) return 0;
  const int prefix = snprintf(out, capacity, "{\"device_id\":\"%s\",", deviceId);
  if (prefix < 0 || static_cast<size_t>(prefix) >= capacity) return 0;
  size_t used = prefix;
  auto append = [&](const char* format, double value) {
    const int n = snprintf(out + used, capacity - used, format, value);
    if (n < 0 || static_cast<size_t>(n) >= capacity - used) return false;
    used += n;
    return used <= UDP_PAYLOAD_LIMIT;
  };
  if (!append("\"timestamp\":%.6f,\"amplitudes\":[", frame.timeUs / 1e6)) return 0;
  for (size_t i = 0; i < sizeof(frame.iq); i += 2) {
    if (!append(i ? ",%.3f" : "%.3f", hypotf(frame.iq[i], frame.iq[i + 1]))) return 0;
  }
  for (size_t i = 0; i < sizeof(frame.iq); i += 2) {
    if (!append(i ? ",%.4f" : "],\"phases\":[%.4f", atan2f(frame.iq[i], frame.iq[i + 1]))) return 0;
  }
  if (!append("],\"rssi\":%.0f,\"source\":\"esp32\"}", frame.rssi)) return 0;
  return used;
}
