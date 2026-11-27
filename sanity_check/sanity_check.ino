// Sanity check for the LM35 wiring. Uses the normal Arduino functions on purpose.
// Open Serial Monitor at 9600 baud. Room temperature should read roughly 18-30 C.
// Touching the sensor with a finger should raise the value by a few degrees.
//
// Wiring: LM35 +Vs -> 5V, Vout -> A0, GND -> GND (flat face toward you: left, middle, right)

void setup() {
  Serial.begin(9600);
  analogReference(INTERNAL);   // 1.1 V reference: about 0.1 C per ADC step
  delay(100);
  analogRead(A0);              // throw away the first reading after the reference change
}

void loop() {
  long sum = 0;
  for (int i = 0; i < 16; i++) {
    sum += analogRead(A0);
    delay(2);
  }
  float adc = sum / 16.0;
  float volts = adc * 1.1 / 1024.0;
  float celsius = volts * 100.0;   // LM35: 10 mV per degree C

  Serial.print("ADC=");
  Serial.print(adc, 1);
  Serial.print("  V=");
  Serial.print(volts, 4);
  Serial.print("  T=");
  Serial.print(celsius, 1);
  Serial.println(" C");
  delay(500);
}
