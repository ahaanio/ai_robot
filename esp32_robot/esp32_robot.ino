

#include <WiFi.h>
#include <ESPmDNS.h>
#include "esp_camera.h"
#include "esp_http_server.h"
#include "secrets.h"
#include "control_page.h"

const char* ROBOT_NAME = "jarvis-robot";
const int COMMAND_PORT = 3333;

const int TO_PICO = 47;     
const int FROM_PICO = 21;   

WiFiServer commandServer(COMMAND_PORT);
WiFiClient laptop;
String laptopLine = "";
bool laptopWasConnected = false;


struct PhoneCommand { char text[32]; };
QueueHandle_t phoneCommands;
unsigned long lastPhoneMessage = 0;
bool wifiWasConnected = false;


bool startCamera() {
  camera_config_t config = {};
  // How the camera is wired on the Freenove ESP32-S3 board (don't change these)
  config.pin_pwdn = -1;
  config.pin_reset = -1;
  config.pin_xclk = 15;
  config.pin_sccb_sda = 4;
  config.pin_sccb_scl = 5;
  config.pin_d7 = 16;
  config.pin_d6 = 17;
  config.pin_d5 = 18;
  config.pin_d4 = 12;
  config.pin_d3 = 10;
  config.pin_d2 = 8;
  config.pin_d1 = 9;
  config.pin_d0 = 11;
  config.pin_vsync = 6;
  config.pin_href = 7;
  config.pin_pclk = 13;

  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size = FRAMESIZE_VGA;      
  config.jpeg_quality = 12;                
  config.fb_count = 2;
  config.fb_location = CAMERA_FB_IN_PSRAM;
  config.grab_mode = CAMERA_GRAB_LATEST;  

  esp_err_t error = esp_camera_init(&config);
  if (error == ESP_ERR_NOT_SUPPORTED) {

    Serial.println("This camera can't make JPEGs, so I'll convert the pictures.");
    config.pixel_format = PIXFORMAT_RGB565;
    config.frame_size = FRAMESIZE_QVGA;    // 320x240
    error = esp_camera_init(&config);
  }
  if (error != ESP_OK) {
    Serial.printf("CAMERA PROBLEM (error 0x%x)\n", error);
    return false;
  }
  return true;
}

esp_err_t streamHandler(httpd_req_t* request) {
  httpd_resp_set_type(request, "multipart/x-mixed-replace;boundary=frame");
  char header[96];

  while (true) {
    camera_fb_t* photo = esp_camera_fb_get();
    if (!photo) return ESP_FAIL;

    uint8_t* jpeg = photo->buf;
    size_t size = photo->len;
    bool converted = photo->format != PIXFORMAT_JPEG;
    if (converted && !frame2jpg(photo, 80, &jpeg, &size)) {
      esp_camera_fb_return(photo);
      return ESP_FAIL;
    }

    int length = snprintf(header, sizeof(header),
                          "\r\n--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %u\r\n\r\n",
                          (unsigned)size);
    esp_err_t result = httpd_resp_send_chunk(request, header, length);
    if (result == ESP_OK) {
      result = httpd_resp_send_chunk(request, (const char*)jpeg, size);
    }
    if (converted) free(jpeg);
    esp_camera_fb_return(photo);
    if (result != ESP_OK) return result;   
  }
}

esp_err_t photoHandler(httpd_req_t* request) {
  camera_fb_t* photo = esp_camera_fb_get();
  if (!photo) return httpd_resp_send_500(request);

  uint8_t* jpeg = photo->buf;
  size_t size = photo->len;
  bool converted = photo->format != PIXFORMAT_JPEG;
  if (converted && !frame2jpg(photo, 80, &jpeg, &size)) {
    esp_camera_fb_return(photo);
    return httpd_resp_send_500(request);
  }

  httpd_resp_set_type(request, "image/jpeg");
  httpd_resp_set_hdr(request, "Cache-Control", "no-store");   // always a new photo
  esp_err_t result = httpd_resp_send(request, (const char*)jpeg, size);
  if (converted) free(jpeg);
  esp_camera_fb_return(photo);
  return result;
}

esp_err_t pageHandler(httpd_req_t* request) {
  httpd_resp_set_type(request, "text/html");
  return httpd_resp_send(request, CONTROL_PAGE, HTTPD_RESP_USE_STRLEN);
}

esp_err_t commandHandler(httpd_req_t* request) {
  char query[64];
  PhoneCommand command = {};
  bool ok = httpd_req_get_url_query_str(request, query, sizeof(query)) == ESP_OK &&
            httpd_query_key_value(query, "c", command.text, sizeof(command.text)) == ESP_OK;

  for (char* letter = command.text; *letter; letter++) {
    if (*letter == '_') *letter = ' ';
    else if (!isalnum(*letter) && *letter != '.') ok = false;   // ignore anything odd
  }
  if (!ok || command.text[0] == 0) {
    return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "bad command");
  }
  xQueueSend(phoneCommands, &command, pdMS_TO_TICKS(100));
  return httpd_resp_send(request, "ok", HTTPD_RESP_USE_STRLEN);
}

void startWebPages(bool cameraWorks) {
  httpd_handle_t pageServer = NULL;
  httpd_handle_t videoServer = NULL;

  httpd_config_t config = HTTPD_DEFAULT_CONFIG();
  httpd_uri_t page = {};
  page.uri = "/";
  page.method = HTTP_GET;
  page.handler = pageHandler;
  if (httpd_start(&pageServer, &config) == ESP_OK) {
    httpd_register_uri_handler(pageServer, &page);
    httpd_uri_t command = {};
    command.uri = "/cmd";
    command.method = HTTP_GET;
    command.handler = commandHandler;
    httpd_register_uri_handler(pageServer, &command);
    if (cameraWorks) {
      httpd_uri_t photo = {};
      photo.uri = "/photo";
      photo.method = HTTP_GET;
      photo.handler = photoHandler;
      httpd_register_uri_handler(pageServer, &photo);
    }
  }

  if (!cameraWorks) return;

  config.server_port = 81;
  config.ctrl_port += 1;
  httpd_uri_t stream = {};
  stream.uri = "/stream";
  stream.method = HTTP_GET;
  stream.handler = streamHandler;
  if (httpd_start(&videoServer, &config) == ESP_OK) {
    httpd_register_uri_handler(videoServer, &stream);
  }
}

void stopRobot(const char* reason) {
  Serial1.print("\nSTOP\n");
  Serial.printf("%s, so I told the robot to stop.\n", reason);
}

void passCommands() {
  WiFiClient newLaptop = commandServer.accept();
  if (newLaptop) {              
    if (laptop) laptop.stop();
    laptop = newLaptop;
    laptop.setNoDelay(true);   
    laptopWasConnected = true;
    laptopLine = "";
    Serial.println("Laptop connected.");
  }

  PhoneCommand command;
  while (xQueueReceive(phoneCommands, &command, 0) == pdTRUE) {
    Serial1.print(String(command.text) + "\n");
    bool aWhileAgo = lastPhoneMessage == 0 || millis() - lastPhoneMessage > 300;
    if (laptop && laptop.connected() && aWhileAgo) {
      laptop.print("PHONE\n");
      lastPhoneMessage = millis();
    }
  }

 
  while (laptop && laptop.available()) {
    char letter = laptop.read();
    if (letter == '\n') {
      Serial1.print(laptopLine + "\n");
      laptopLine = "";
    } else if (laptopLine.length() < 64) {
      laptopLine += letter;
    }
  }

  static String picoLine = "";
  while (Serial1.available()) {
    char letter = Serial1.read();
    if (letter == '\n') {
      if (laptop && laptop.connected()) laptop.print(picoLine + "\n");
      picoLine = "";
    } else if (picoLine.length() < 64) {
      picoLine += letter;
    }
  }


  if (laptopWasConnected && !laptop.connected()) {
    laptop.stop();
    laptopWasConnected = false;
    stopRobot("Laptop disconnected");
  }
}
void setup() {
  Serial.begin(115200);                                     
  Serial1.begin(115200, SERIAL_8N1, FROM_PICO, TO_PICO);    
  delay(500);
  Serial.println("\nJarvis robot starting...");

  phoneCommands = xQueueCreate(10, sizeof(PhoneCommand));
  bool cameraWorks = startCamera();
  Serial.println(cameraWorks ? "Camera OK" : "No camera, but commands will still work");

  WiFi.mode(WIFI_STA);
  WiFi.setHostname(ROBOT_NAME);
  WiFi.setSleep(false);                                      // less lag
  WiFi.begin(WIFI_NAME, WIFI_PASSWORD);
  Serial.print("Connecting to WiFi");
  int tries = 0;
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print(".");
    if (++tries % 40 == 0) {
      Serial.println("\nStill trying. Check the name and password in secrets.h, "
                     "and that it's 2.4 GHz WiFi.");
    }
  }
  wifiWasConnected = true;

  Serial.print("\nConnected! Robot address: ");
  Serial.println(WiFi.localIP());
  if (MDNS.begin(ROBOT_NAME)) {
    Serial.printf("Control page: http://%s.local\n", ROBOT_NAME);
  }

  startWebPages(cameraWorks);
  commandServer.begin();
  Serial.println("READY");
}

void loop() {
  bool wifiConnected = WiFi.status() == WL_CONNECTED;
  if (wifiWasConnected && !wifiConnected) stopRobot("WiFi lost");
  wifiWasConnected = wifiConnected;                          

  passCommands();
  delay(2);
}
