// Real-time temperature acquisition with an LM35, bare-metal on an Arduino Uno R3
// (ATmega328P, 16 MHz). No analogRead(), no Serial: Timer1, ADC and UART are set up
// directly through their registers.
//
// Signal chain
//   Timer1 (CTC, 1600 Hz) --ISR--> start ADC conversion
//   ADC complete ISR: read 10-bit sample, accumulate 16 samples, sum >> 2 = 12-bit result (oversampling)
//   main loop (100 Hz): convert to centi-degrees C, apply moving average and IIR low-pass
//   UART (57600 baud): one CSV line per output sample
//
// CSV columns:  t_ms, raw_cC, os_cC, ma_cC, iir_cC, isr_ticks, overruns
//   raw_cC     single 10-bit conversion (no processing), centi-degrees C (2150 = 21.50 C)
//   os_cC      16x oversampled 12-bit value
//   ma_cC      8-point moving average of os_cC
//   iir_cC     first-order IIR low-pass of os_cC, alpha = 1/8
//   isr_ticks  longest ADC ISR so far, in Timer1 ticks (1 tick = 0.5 us)
//   overruns   number of times a result was overwritten before the main loop read it
//
// Wiring: LM35 +Vs -> 5V, Vout -> A0, GND -> GND. 100 nF between 5V and GND next to the sensor.

#include <avr/io.h>
#include <avr/interrupt.h>
#include <stdint.h>

// ---------------- configuration ----------------
#define F_SAMPLE_HZ     1600UL   // ADC sampling rate
#define OVERSAMPLE      16       // 16 samples: sum >> 2 gives a 12-bit value
#define VREF_MV         1100UL   // internal reference, nominally 1.1 V (tolerance about +-10 %)
#define MA_LEN          8        // moving average length
#define IIR_SHIFT       3        // alpha = 1 / 2^3
#define IIR_FRAC_BITS   4        // extra fractional bits kept in the IIR state
#define WARMUP_SAMPLES  64       // conversions discarded after the reference is switched
#define BAUD            57600UL
#define OUTPUT_PERIOD_MS (1000UL * OVERSAMPLE / F_SAMPLE_HZ)   // 10 ms

// ---------------- shared state (ISR <-> main) ----------------
static volatile uint16_t g_sum        = 0;
static volatile uint8_t  g_count      = 0;
static volatile uint16_t g_last_raw   = 0;
static volatile uint16_t g_os_value   = 0;
static volatile uint8_t  g_os_ready   = 0;
static volatile uint16_t g_isr_max    = 0;
static volatile uint8_t  g_overruns   = 0;
static volatile uint8_t  g_warmup     = WARMUP_SAMPLES;

// ---------------- interrupts ----------------
// Timer1 compare match: just start a conversion, so sampling instants are set by the timer.
ISR(TIMER1_COMPA_vect) {
  ADCSRA |= (1 << ADSC);
}

// ADC conversion complete. Its run time is measured with Timer1 (2 MHz tick).
ISR(ADC_vect) {
  uint16_t t0 = TCNT1;
  uint16_t s = ADC;

  if (g_warmup) {
    g_warmup--;
  } else {
    g_sum += s;
    if (++g_count == OVERSAMPLE) {
      g_os_value = g_sum >> 2;
      g_last_raw = s;
      g_sum = 0;
      g_count = 0;
      if (g_os_ready) g_overruns++;
      g_os_ready = 1;
    }
  }

  uint16_t dt = (uint16_t)(TCNT1 - t0);
  if (dt > g_isr_max) g_isr_max = dt;
}

// ---------------- UART (register level) ----------------
static void uart_init(void) {
  UCSR0A = (1 << U2X0);                              // double speed
  UBRR0  = (uint16_t)((F_CPU + 4UL * BAUD) / (8UL * BAUD) - 1);
  UCSR0B = (1 << TXEN0);                             // transmitter only
  UCSR0C = (1 << UCSZ01) | (1 << UCSZ00);            // 8 data bits, no parity, 1 stop bit
}

static void uart_putc(char c) {
  while (!(UCSR0A & (1 << UDRE0))) { }
  UDR0 = c;
}

static void uart_puts(const char* s) {
  while (*s) uart_putc(*s++);
}

static void uart_print_i32(int32_t v) {
  char buf[12];
  uint8_t n = 0;
  uint32_t u;
  if (v < 0) { uart_putc('-'); u = (uint32_t)(-v); } else { u = (uint32_t)v; }
  do { buf[n++] = '0' + (u % 10); u /= 10; } while (u);
  while (n) uart_putc(buf[--n]);
}

// ---------------- setup ----------------
static void timer1_init(void) {
  TCCR1A = 0;
  TCCR1B = (1 << WGM12) | (1 << CS11);                       // CTC, clk/8 = 2 MHz
  OCR1A  = (uint16_t)(F_CPU / (8UL * F_SAMPLE_HZ) - 1);      // 1249 -> 1600 Hz
  TIMSK1 = (1 << OCIE1A);
}

static void adc_init(void) {
  ADMUX  = (1 << REFS1) | (1 << REFS0);                      // internal 1.1 V reference, channel 0 (A0)
  ADCSRB = 0;
  DIDR0  = (1 << ADC0D);                                     // disconnect the digital input buffer on A0
  ADCSRA = (1 << ADEN) | (1 << ADIE)                         // enable, interrupt on completion
         | (1 << ADPS2) | (1 << ADPS1) | (1 << ADPS0);       // clk/128 = 125 kHz
}

void setup() {
  cli();
  uart_init();
  uart_puts("# t_ms,raw_cC,os_cC,ma_cC,iir_cC,isr_ticks,overruns\n");
  adc_init();
  timer1_init();
  sei();
}

// ---------------- main loop: processing at 100 Hz ----------------
static int16_t  ma_buf[MA_LEN];
static uint8_t  ma_idx = 0;
static int32_t  ma_sum = 0;
static int32_t  iir_state = 0;
static uint8_t  filters_primed = 0;
static uint32_t t_ms = 0;

void loop() {
  if (!g_os_ready) return;

  uint16_t os, raw, isr;
  uint8_t ovr;
  cli();
  os  = g_os_value;
  raw = g_last_raw;
  isr = g_isr_max;
  ovr = g_overruns;
  g_os_ready = 0;
  sei();

  // 12-bit code -> centi-degrees C:  T = code / 4096 * Vref * 100  ->  code * Vref_mV * 10 / 4096
  int32_t os_cC  = ((uint32_t)os  * (VREF_MV * 10UL) + 2048UL) / 4096UL;
  // single 10-bit conversion: code / 1024 * Vref * 100
  int32_t raw_cC = ((uint32_t)raw * (VREF_MV * 10UL) + 512UL) / 1024UL;

  // start the filters from the first value so there is no startup transient
  if (!filters_primed) {
    for (uint8_t i = 0; i < MA_LEN; i++) ma_buf[i] = (int16_t)os_cC;
    ma_sum = (int32_t)os_cC * MA_LEN;
    iir_state = os_cC << IIR_FRAC_BITS;
    filters_primed = 1;
  }

  // moving average (ring buffer, running sum)
  ma_sum += os_cC - ma_buf[ma_idx];
  ma_buf[ma_idx] = (int16_t)os_cC;
  ma_idx = (ma_idx + 1) % MA_LEN;
  int32_t ma_cC = (ma_sum + MA_LEN / 2) / MA_LEN;

  // IIR low-pass: y[n] = y[n-1] + (x[n] - y[n-1]) / 2^IIR_SHIFT, fixed point
  iir_state += ((os_cC << IIR_FRAC_BITS) - iir_state) >> IIR_SHIFT;
  int32_t iir_cC = (iir_state + (1 << (IIR_FRAC_BITS - 1))) >> IIR_FRAC_BITS;

  uart_print_i32(t_ms);    uart_putc(',');
  uart_print_i32(raw_cC);  uart_putc(',');
  uart_print_i32(os_cC);   uart_putc(',');
  uart_print_i32(ma_cC);   uart_putc(',');
  uart_print_i32(iir_cC);  uart_putc(',');
  uart_print_i32(isr);     uart_putc(',');
  uart_print_i32(ovr);     uart_putc('\n');

  t_ms += OUTPUT_PERIOD_MS;
}
