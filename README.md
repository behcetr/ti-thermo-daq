# Bare-Metal Temperature Acquisition and Digital Filtering

### Arduino Uno R3 (ATmega328P) + Texas Instruments LM35DZ

A real-time temperature data-acquisition project built around the TI
LM35DZ analog temperature sensor and an Arduino Uno R3. The firmware
configures the ATmega328P peripherals directly through registers rather
than using `analogRead()` or `Serial`. It samples the sensor, applies
oversampling and digital filters using fixed-point arithmetic, and
streams measurements to a Python-based logging and analysis pipeline.

The project evaluates the trade-off between measurement noise and
response time using data collected from the physical hardware.

## Project results

The following results were obtained from the real-hardware recording
`run2.csv` (90 seconds, 9,000 samples).

  Measurement                         Result
  ------------------------------- ----------
  Initial baseline temperature      23.42 °C
  Peak temperature                  26.28 °C
  Measured temperature increase      2.86 °C
  Time of peak temperature            50.0 s
  Recording duration                  90.0 s
  Samples recorded                     9,000
  Longest ADC ISR                     4.0 µs
  Overruns                                 0

### Noise performance

Noise was evaluated over the initial quiet interval reported by the
analysis script (0.4--10.4 s), using detrended standard deviation.

  -----------------------------------------------------------------------
  Signal             Std. dev. (°C)    Noise reduction  10--90% rise time
                                               vs. raw                (s)
  -------------- ------------------ ------------------ ------------------
  Raw (10-bit)                0.098               1.0×              11.32

  16×                         0.028               3.5×              13.65
  oversampled                                          

  Moving average              0.012               8.5×              13.63
  (8)                                                  

  IIR (α = 1/8)               0.009              10.5×              13.60
  -----------------------------------------------------------------------

The IIR-filtered signal had the lowest measured noise in this recording,
reducing the standard deviation by approximately 10.5× relative to the
raw signal. The filtered signals have a longer measured 10--90% rise
time than the raw signal. These rise times describe the complete
measured heating transient and include the sensor's thermal response,
the manually applied heating, sampling, and digital filtering; they
should not be interpreted as the sensor's isolated datasheet response
time.

### Measurement plot

Save the generated plot as `docs/results_run2.png` in the repository.

![LM35 real-hardware recording: raw and filtered signals, noise detail,
and heating-step rise-time analysis](docs/results_run2.png)

## Signal chain

``` text
Timer1 CTC (1600 Hz) --ISR--> start ADC conversion
ADC complete ISR --> 10-bit sample --> accumulate 16 --> sum >> 2 = 12-bit value
main loop (100 Hz) --> centi-degrees C --> 8-point moving average
                                       --> first-order IIR low-pass (alpha = 1/8)
UART 57600 baud --> CSV line per output sample --> tools/analyze.py
```

  -----------------------------------------------------------------------
  Block                               Implementation
  ----------------------------------- -----------------------------------
  Sample clock                        Timer1 in CTC mode, clk/8 = 2 MHz,
                                      `OCR1A = 1249` gives 1600 Hz

  ADC                                 Internal 1.1 V reference, prescaler
                                      128 (125 kHz), conversion-complete
                                      interrupt, digital input buffer on
                                      A0 disabled

  Oversampling                        16 samples summed and shifted right
                                      by 2, increasing the output
                                      resolution by 2 bits under suitable
                                      noise conditions

  Filters                             Integer/fixed-point moving average
                                      with a running sum and first-order
                                      IIR with α = 1/8

  Timing check                        ADC ISR measures its execution time
                                      with Timer1 (1 tick = 0.5 µs)

  UART                                `UBRR0` and `U2X0` configured
                                      manually; transmitter only
  -----------------------------------------------------------------------

CSV columns:

`t_ms, raw_cC, os_cC, ma_cC, iir_cC, isr_ticks, overruns`

Temperature values are in centi-degrees Celsius (for example, `2150`
means `21.50 °C`). `overruns` counts results the main loop failed to
read in time and should remain at zero.

## Hardware

  -----------------------------------------------------------------------
  Part                                Notes
  ----------------------------------- -----------------------------------
  Arduino Uno R3 (ATmega328P)         This project targets the Uno R3,
                                      not the Uno R4, which uses a
                                      different microcontroller

  TI LM35DZ                           Analog temperature sensor; nominal
                                      output scale is 10 mV/°C

  100 nF ceramic capacitor            Connected between the sensor supply
                                      (5 V) and GND, close to the sensor

  Breadboard and jumper wires         Used for the circuit connections
  -----------------------------------------------------------------------

### LM35DZ wiring

With the flat face of the TO-92 package facing you and the pins pointing
down:

``` text
       left        middle       right
       +Vs          Vout         GND
        |             |            |
       5V            A0           GND
                    Arduino

100 nF capacitor: one leg to 5V, the other to GND, close to the sensor.
```

If the sensor becomes hot immediately after connecting USB power,
disconnect it and check the pin orientation and wiring before powering
it again.

## Build and run

1.  Connect the circuit as shown above.

2.  Open `sanity_check/sanity_check.ino` in the Arduino IDE, select
    **Arduino Uno**, upload it, and open Serial Monitor at **9600
    baud**. At room temperature, the reading should be plausible and
    should rise when the sensor body is gently warmed.

3.  Open `thermo_daq/thermo_daq.ino`, select **Arduino Uno**, and upload
    the data-acquisition firmware.

4.  The firmware streams CSV data at **57600 baud**. Close the Arduino
    Serial Monitor before starting the Python logger because the serial
    port cannot normally be shared by both programs.

5.  Install the Python dependencies:

    ``` bash
    python -m pip install pyserial numpy matplotlib
    ```

6.  Record data. Replace `COM5` with the serial port assigned to your
    Arduino:

    ``` bash
    python tools/logger.py COM5 --seconds 90 --out run2.csv
    ```

7.  Analyze the recording and save a separate results image:

    ``` bash
    python tools/analyze.py run2.csv --out results_run2.png
    ```

8.  Create a `docs` directory if it does not exist, then copy
    `results_run2.png` into it as `docs/results_run2.png` so the image
    link above renders on GitHub.

## Experiment and analysis method

For the `run2.csv` recording, the sensor was initially left undisturbed,
then warmed by contact with a finger, and finally released to cool. The
plot shows the heating transient beginning at approximately 21 seconds
and a peak near 50 seconds, followed by cooling.

The analysis script:

-   Measures noise in the initial quiet window (0.4--10.4 seconds for
    the reported run) using detrended standard deviation.
-   Estimates the baseline from the first 2 seconds.
-   Detects the smoothed peak after the baseline period.
-   Calculates shared 10% and 90% thresholds between the baseline and
    peak.
-   Finds the threshold crossings during the heating interval, before
    cooling.
-   Reports the 10--90% rise time for the raw, oversampled,
    moving-average, and IIR signals.

The rise-time calculation is based on this manually induced heating
transient. The precise result can vary with finger contact, ambient
conditions, sensor placement, and the analysis settings.

## What I learned

-   Oversampling can improve effective resolution when the input
    contains suitable small variations between samples; it does not
    automatically create additional information when samples are
    perfectly correlated or the noise conditions are unsuitable.
-   Moving-average and IIR low-pass filters reduce short-term
    measurement noise, but smoothing introduces a response-time
    trade-off.
-   In this recording, the IIR output had the lowest standard deviation
    (0.009 °C) and approximately 10.5× noise reduction relative to the
    raw signal.
-   The measured rise time depends on the entire measurement setup and
    the chosen threshold-detection method, not only on the sensor.
-   The internal 1.1 V ADC reference can have significant
    device-to-device tolerance. Absolute temperature accuracy should
    therefore be checked against a trusted reference thermometer and
    calibrated where necessary.

## Possible next steps

-   Calibrate the measurement chain against a reference thermometer and
    estimate offset and gain.
-   Repeat the experiment several times under controlled conditions and
    report mean and variation of the results.
-   Compare different moving-average lengths and IIR coefficients to
    quantify the noise-versus-response-time trade-off.
-   Trigger ADC conversions directly from the Timer1 compare event
    (using `ADATE` and `ADTS`) to reduce conversion-start timing
    overhead.
-   Add a digital TI temperature sensor such as the TMP117 over I²C and
    compare its readings with the LM35DZ.
-   Add a live Python plot of the serial data stream.

## Repository structure

``` text
ti-thermo-daq/
├── sanity_check/
│   └── sanity_check.ino
├── thermo_daq/
│   └── thermo_daq.ino
├── tools/
│   ├── logger.py
│   └── analyze.py
├── docs/
│   └── results_run2.png
├── run2.csv
└── README.md
```

The CSV recording is included in the structure above as an example of a
local experiment file; include it in the public repository only if you
want to publish the raw measurement data.
