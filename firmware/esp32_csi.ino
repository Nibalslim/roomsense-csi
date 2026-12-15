/*
 * Simulated verification does not test a radio. This sketch is compile-tested
 * for an original ESP32 using Arduino-ESP32 2.0.17. It still needs board tests.
 * Copy config.example.h to csi_local_config.h for local WiFi and receiver settings.
 * Each frame includes a configured sensor ID. No packet payloads are inspected.
 */
#include <WiFi.h>
#include <WiFiUdp.h>
#include "esp_wifi.h"
#include "esp_timer.h"
#include "frame_json.h"

#if __has_include("csi_local_config.h")
#include "csi_local_config.h"
#else
#include "config.example.h"
#endif

static WiFiUDP udp;
static QueueHandle_t captures;

// Called on the WiFi task. Copy only the raw samples. The sending task
// may fall behind, in which case the most recent capture replaces the old one.
static void onCsi(void*, wifi_csi_info_t* info) {
  if (!info || !info->buf || info->len != LLTF_BYTES) return;
  Capture frame;
  frame.timeUs = esp_timer_get_time();
  frame.rssi = info->rx_ctrl.rssi;
  // ESP-IDF may flag the first four bytes as invalid. Always skip them so
  // every frame uses the same subcarriers in the same order.
  memcpy(frame.iq, info->buf + SKIP_BYTES, sizeof(frame.iq));
  xQueueOverwrite(captures, &frame);
}

void setup() {
  Serial.begin(115200);
  captures = xQueueCreate(1, sizeof(Capture));
  if (!captures) {
    Serial.println("CSI queue allocation failed");
    return;
  }

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Joining WiFi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
  }
  Serial.printf("\nConnected, IP %s, channel %d\n",
                WiFi.localIP().toString().c_str(), WiFi.channel());

  // Use one legacy training field. Additional HT fields have different
  // lengths and can exceed the one-datagram limit of Arduino WiFiUDP.
  ESP_ERROR_CHECK(esp_wifi_set_bandwidth(WIFI_IF_STA, WIFI_BW_HT20));
  wifi_csi_config_t config = {};
  config.lltf_en = true;
  config.channel_filter_en = true;
  ESP_ERROR_CHECK(esp_wifi_set_csi_config(&config));
  ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(&onCsi, nullptr));
  ESP_ERROR_CHECK(esp_wifi_set_csi(true));
  Serial.println("CSI enabled; sending JSON frames over UDP.");
}

void loop() {
  if (!captures) {
    delay(1000);
    return;
  }
  Capture frame;
  if (xQueueReceive(captures, &frame, portMAX_DELAY) != pdTRUE) return;
  static char json[UDP_PAYLOAD_LIMIT + 1];
  const size_t length = encodeFrame(frame, json, sizeof(json), DEVICE_ID);
  if (!length || !udp.beginPacket(RECEIVER_IP, RECEIVER_PORT) ||
      udp.write(reinterpret_cast<const uint8_t*>(json), length) != length ||
      !udp.endPacket()) {
    Serial.println("CSI frame dropped during encoding or transmission");
  }
}
