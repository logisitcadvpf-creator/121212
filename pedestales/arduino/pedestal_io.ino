/*
 * PEDESTAL IO - Firmware unico (entrada-hora / salida-hora / abonados)
 *
 * El MISMO firmware sirve para los 3 pedestales: la identidad de cada uno la
 * define el device_id del config Python (exa_io_config.json), NO el .ino.
 * El script Python (exa_io_minimal.py) comanda la barrera por serial.
 *
 * Comandos serial:
 *   R1, R2, R3 -> pulso en el rele correspondiente + responde "ACK:Rn"
 *   PING / ?   -> responde "OK"
 *   VERSION    -> responde el tag de firmware (cosmetico)
 *
 * Hardware:
 *   - Rele 1: Pin 2   (barrera principal)
 *   - Rele 2: Pin 3   (opcional)
 *   - Rele 3: Pin 4   (opcional)
 *
 * IMPORTANTE - nivel del rele (active-LOW vs active-HIGH):
 *   Muchos modulos rele (placas azules con optoacoplador) son ACTIVE-LOW: el
 *   rele se ACTIVA con LOW y descansa con HIGH. Si el firmware deja el pin en
 *   LOW en reposo, la barrera queda abierta al encender ("al iniciar la barrera
 *   se abre / la orden esta invertida"). Por eso el nivel es parametrizable y el
 *   reposo se fija ANTES de poner el pin como salida (evita el glitch de boot).
 *   -> Si al flashear la barrera se abre sola o el pulso queda al reves,
 *      cambia RELAY_ACTIVE_LOW (1 <-> 0) y volve a flashear.
 */

#include <avr/wdt.h>

// ===== NIVEL DEL RELE =====
//   1 = modulo ACTIVE-LOW  (rele activa con LOW)   <- el mas comun
//   0 = modulo ACTIVE-HIGH (rele activa con HIGH)
#define RELAY_ACTIVE_LOW 1

#if RELAY_ACTIVE_LOW
  #define RELAY_ON  LOW
  #define RELAY_OFF HIGH
#else
  #define RELAY_ON  HIGH
  #define RELAY_OFF LOW
#endif

// ===== CONFIGURACION =====
#define RELAY1_PIN 2
#define RELAY2_PIN 3
#define RELAY3_PIN 4

#define RELAY_PULSE_MS 500   // duracion del pulso de apertura
#define MAX_CMD_LEN 16
#define BAUD_RATE 115200

#define FW_VERSION "PEDESTAL_IO_MINIMAL"  // cosmetico; la identidad real va en el config Python

// ===== VARIABLES GLOBALES =====
char cmdBuf[MAX_CMD_LEN + 1];
uint8_t cmdLen = 0;

// Deja un pin en REPOSO sin glitch: precarga el nivel OFF y recien ahi lo pone
// como salida, asi nunca pasa por un estado que energice el rele en el boot.
void initRelayPin(uint8_t pin) {
  digitalWrite(pin, RELAY_OFF);  // estado de reposo (latch/pull-up) antes de ser salida
  pinMode(pin, OUTPUT);
  digitalWrite(pin, RELAY_OFF);  // asegura reposo ya como salida
}

// ===== SETUP =====
void setup() {
  // Deshabilitar watchdog durante setup
  wdt_disable();

  // Reles en REPOSO desde el arranque (la barrera NO se abre al encender)
  initRelayPin(RELAY1_PIN);
  initRelayPin(RELAY2_PIN);
  initRelayPin(RELAY3_PIN);

  // Iniciar serial
  Serial.begin(BAUD_RATE);
  delay(100);

  // Habilitar watchdog (8 segundos)
  wdt_enable(WDTO_8S);

  // Anunciar que estamos listos
  Serial.println(F("READY"));
}

// ===== ACTIVAR RELE (pulso momentaneo) =====
void activateRelay(uint8_t pin, const char* relay_name) {
  // Enviar ACK inmediato
  Serial.print(F("ACK:"));
  Serial.println(relay_name);
  Serial.flush();

  wdt_reset();

  // Pulso: activar -> esperar -> volver a reposo
  digitalWrite(pin, RELAY_ON);
  delay(RELAY_PULSE_MS);
  digitalWrite(pin, RELAY_OFF);

  wdt_reset();
}

// ===== PROCESAR COMANDO =====
void processCommand(const char* cmd) {
  if (strcmp(cmd, "R1") == 0) {
    activateRelay(RELAY1_PIN, "R1");
  }
  else if (strcmp(cmd, "R2") == 0) {
    activateRelay(RELAY2_PIN, "R2");
  }
  else if (strcmp(cmd, "R3") == 0) {
    activateRelay(RELAY3_PIN, "R3");
  }
  else if (strcmp(cmd, "PING") == 0 || strcmp(cmd, "?") == 0) {
    Serial.println(F("OK"));
  }
  else if (strcmp(cmd, "VERSION") == 0) {
    Serial.println(F(FW_VERSION));
  }
  // Comando desconocido - ignorar silenciosamente
}

// ===== LOOP PRINCIPAL =====
void loop() {
  wdt_reset();

  while (Serial.available() > 0) {
    char c = Serial.read();

    if (c == '\n' || c == '\r') {
      if (cmdLen > 0) {
        cmdBuf[cmdLen] = '\0';
        processCommand(cmdBuf);
        cmdLen = 0;
      }
    }
    else if (cmdLen < MAX_CMD_LEN && c >= 32 && c <= 126) {
      cmdBuf[cmdLen++] = c;
    }
  }
}
