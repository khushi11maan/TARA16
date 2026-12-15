================================================================================
                           TARA16 ARCHITECTURE README
================================================================================

1. PROJECT STRUCTURE
--------------------
.
├── TARA16.circ                  # Main Logisim circuit file
├── TARA16_documentation.pdf     # Architecture documentation and specs
├── README.txt                   # This readme file
├── tara2logisim.py              # Memory dump to Logisim hex converter script
└── progs/                       # Directory containing sample program hex files


2. MEMORY ARCHITECTURE & BANKING
--------------------------------
The TARA16 architecture uses a 16-bit big-endian word system organized into a 
two-bank RAM design (32K x 8 bits each):

  • Top RAM (RAM1)    : Higher Byte  (holds EVEN addresses:  RAM1[j] = mem[2j])
  • Bottom RAM (RAM2) : Lower Byte   (holds ODD addresses:   RAM2[j] = mem[2j+1])

A complete 16-bit word stored at address 2j is composed as:
  Word(2j) = { mem[2j], mem[2j+1] } = { RAM1[j], RAM2[j] }


3. CONVERTER SCRIPT (tara2logisim.py)
-------------------------------------
The conversion script takes a standard emulator CSV memory dump and splits it 
into separate hex image files for RAM1 (Upper Bank) and RAM2 (Lower Bank).

Input Format:
  CSV file with one byte per row formatted as: address,hex,decimal
  Example row: 0x0000,18,24

Output Files:
  • <prefix>_RAM1.hex  (Even address bytes -> Top RAM / Higher Byte)
  • <prefix>_RAM2.hex  (Odd address bytes  -> Bottom RAM / Lower Byte)

Usage Example:
  $ python3 tara2logisim.py memory_dump_first20primes.csv -o prime20

  Output generated:
  - prime20_RAM1.hex
  - prime20_RAM2.hex


4. LOADING HEX IMAGES IN LOGISIM
--------------------------------
To load your compiled programs into the TARA16 Logisim circuit:

  1. Open `TARA16.circ` in Logisim.
  2. Locate the memory bank components:
     - Top RAM (RAM 32K x 8)   -> Higher Byte
     - Bottom RAM (RAM 32K x 8)-> Lower Byte
  3. Load Upper Bank (RAM1):
     - Right-click the **Top RAM** component.
     - Select **"Load Image..."**
     - Choose `<prefix>_RAM1.hex` (e.g., `prime20_RAM1.hex`).
  4. Load Lower Bank (RAM2):
     - Right-click the **Bottom RAM** component.
     - Select **"Load Image..."**
     - Choose `<prefix>_RAM2.hex` (e.g., `prime20_RAM2.hex`).
  5. Reset the circuit clock/registers and begin simulation.
================================================================================