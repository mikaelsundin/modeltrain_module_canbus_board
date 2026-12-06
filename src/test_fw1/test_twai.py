import time
import board
import canio

# Configure TWAI (CAN)
can = canio.CAN(
    tx=board.IO8,
    rx=board.IO10,
    baudrate=125000
)

counter = 0

while True:
    # Standard 11-bit CAN ID
    message = canio.Message(
        id=0x123,
        extended=True,
        data=bytes([counter & 0xFF, (counter >> 8) & 0xFF])
    )

    try:
        can.send(message)
        print(f"Sent CAN frame: ID=0x{message.id:03X} DATA={message.data.hex()}")
    except Exception as e:
        print("Send failed:", e)

    counter += 1
    time.sleep(1.0)