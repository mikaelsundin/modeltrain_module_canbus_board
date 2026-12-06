from .address import Address
from .message_types import MessageTypeIndicator, is_known_mti
from .can_message import CanMessage

class Message:
    source = None
    destination = None
    data = bytes(8)
    def __init__(self, message_type:MessageTypeIndicator, data:bytes | bytearray = None, source:Address = None, destination:Address = None, frame_id:int = None) -> None:
        self.source = source
        self.destination = destination
        self.data = data
        self.message_type = message_type
        self.frame_id = frame_id

    def get_can_header(self) -> int:
        if self.source is None:
            raise Exception("No source node set")        
        else:
            return self.message_type.get_can_header(self.source, self.destination, self.frame_id)
        
    def get_can_header_bytes(self) -> bytes:
        if self.source is None:
            raise Exception("No source node set")        
        else:
            return self.message_type.get_can_header_bytes(self.source, self.destination, self.frame_id)
    
    def get_mti(self) -> bytes:
        return self.message_type.get_mti()

    @classmethod
    def from_can_message(cls, message:CanMessage):
        if message.is_extended_id:
            mti = MessageTypeIndicator.from_can_header(message.arbitration_id)
            frame_id = None
            destination = None

            frame_type = message.arbitration_id >> 24

            if frame_type == 0x1A:
                # complete frame
                frame_id = None
            elif frame_type == 0x1B:
                # first frame
                frame_id = 1
            elif frame_type == 0x1D:
                # final frame
                frame_id = -1
            elif frame_type == 0x1C:
                # Middle frame
                frame_id = 2
    
            if is_known_mti(mti):
                return cls(mti,message.data, Address(alias=message.arbitration_id & 0xFFF), destination, frame_id)
            else:
                return None
        else:
            return None
        
