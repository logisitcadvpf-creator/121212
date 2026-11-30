/*
 * PEDESTAL SALIDA - Control de Barrera con Arduino
 *
 * Lectura de entradas digitales (finales de carrera)
 * Control de relés mediante comandos seriales
 *
 * Comandos:
 *   R1 - Activa relé 1 (barrera)
 *   R2 - Activa relé 2
 *   R3 - Activa relé 3
 *
 * Salida:
 *   IN:X,X,X,X - Estado de las 4 entradas (0=abierto, 1=cerrado)
 */

// Pines de los relés (ajustar según tu configuración)
const int RELAY_1 = 8;
const int RELAY_2 = 9;
const int RELAY_3 = 10;

// Pines de las entradas (finales de carrera)
const int INPUT_1 = 2;  // Final de carrera barrera cerrada
const int INPUT_2 = 3;  // Final de carrera barrera abierta (opcional)
const int INPUT_3 = 4;  // Reservado
const int INPUT_4 = 5;  // Reservado

// Tiempo de activación del relé (en milisegundos)
const unsigned long RELAY_PULSE_TIME = 500;  // 500ms = medio segundo

// Variables de estado
String inputBuffer = "";
unsigned long lastInputSend = 0;
const unsigned long INPUT_SEND_INTERVAL = 500;  // Enviar estado cada 500ms

// Control de pulsos de relés
unsigned long relay1_start = 0;
unsigned long relay2_start = 0;
unsigned long relay3_start = 0;
bool relay1_active = false;
bool relay2_active = false;
bool relay3_active = false;

void setup() {
  // Inicializar comunicación serial
  Serial.begin(9600);

  // Configurar pines de relés como salida (ACTIVO EN BAJO - relés normalmente abiertos)
  pinMode(RELAY_1, OUTPUT);
  pinMode(RELAY_2, OUTPUT);
  pinMode(RELAY_3, OUTPUT);

  // Apagar todos los relés (HIGH = apagado para relés activos en bajo)
  digitalWrite(RELAY_1, HIGH);
  digitalWrite(RELAY_2, HIGH);
  digitalWrite(RELAY_3, HIGH);

  // Configurar pines de entrada con pull-up interno
  pinMode(INPUT_1, INPUT_PULLUP);
  pinMode(INPUT_2, INPUT_PULLUP);
  pinMode(INPUT_3, INPUT_PULLUP);
  pinMode(INPUT_4, INPUT_PULLUP);

  // Esperar un momento para estabilizar
  delay(100);

  // Enviar estado inicial
  sendInputStatus();
}

void loop() {
  // Procesar comandos seriales
  processSerialCommands();

  // Controlar temporizadores de relés
  handleRelayTimers();

  // Enviar estado de entradas periódicamente
  unsigned long currentTime = millis();
  if (currentTime - lastInputSend >= INPUT_SEND_INTERVAL) {
    sendInputStatus();
    lastInputSend = currentTime;
  }
}

void processSerialCommands() {
  while (Serial.available() > 0) {
    char inChar = (char)Serial.read();

    if (inChar == '\n' || inChar == '\r') {
      // Comando completo recibido
      if (inputBuffer.length() > 0) {
        processCommand(inputBuffer);
        inputBuffer = "";
      }
    } else {
      inputBuffer += inChar;
    }
  }
}

void processCommand(String command) {
  command.trim();
  command.toUpperCase();

  if (command == "R1") {
    activateRelay(1);
  } else if (command == "R2") {
    activateRelay(2);
  } else if (command == "R3") {
    activateRelay(3);
  } else if (command == "?") {
    // Comando de consulta - enviar estado inmediatamente
    sendInputStatus();
  }
}

void activateRelay(int relayNumber) {
  unsigned long currentTime = millis();

  switch (relayNumber) {
    case 1:
      digitalWrite(RELAY_1, LOW);  // Activar (LOW = encendido para relés activos en bajo)
      relay1_start = currentTime;
      relay1_active = true;
      break;
    case 2:
      digitalWrite(RELAY_2, LOW);
      relay2_start = currentTime;
      relay2_active = true;
      break;
    case 3:
      digitalWrite(RELAY_3, LOW);
      relay3_start = currentTime;
      relay3_active = true;
      break;
  }
}

void handleRelayTimers() {
  unsigned long currentTime = millis();

  // Relé 1
  if (relay1_active && (currentTime - relay1_start >= RELAY_PULSE_TIME)) {
    digitalWrite(RELAY_1, HIGH);  // Desactivar
    relay1_active = false;
  }

  // Relé 2
  if (relay2_active && (currentTime - relay2_start >= RELAY_PULSE_TIME)) {
    digitalWrite(RELAY_2, HIGH);
    relay2_active = false;
  }

  // Relé 3
  if (relay3_active && (currentTime - relay3_start >= RELAY_PULSE_TIME)) {
    digitalWrite(RELAY_3, HIGH);
    relay3_active = false;
  }
}

void sendInputStatus() {
  // Leer estado de las entradas (invertido porque usamos INPUT_PULLUP)
  // INPUT_PULLUP: HIGH=abierto, LOW=cerrado
  // Invertimos para que 1=cerrado, 0=abierto (más intuitivo)
  int in1 = !digitalRead(INPUT_1);
  int in2 = !digitalRead(INPUT_2);
  int in3 = !digitalRead(INPUT_3);
  int in4 = !digitalRead(INPUT_4);

  // Enviar en formato: IN:X,X,X,X
  Serial.print("IN:");
  Serial.print(in1);
  Serial.print(",");
  Serial.print(in2);
  Serial.print(",");
  Serial.print(in3);
  Serial.print(",");
  Serial.println(in4);
}
