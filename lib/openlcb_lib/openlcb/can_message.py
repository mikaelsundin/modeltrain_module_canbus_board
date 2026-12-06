class CanMessage:
    
    def __init__(self, arbitration_id, data, is_extended_id=False):
        self.id = arbitration_id
        self.arbitration_id = arbitration_id
        
        self.data = data
        self.is_extended_id = is_extended_id

    def __str__(self):
        id_str = f"{self.id:08X}"
        data_str = ":".join(f"{b:02x}" for b in self.data)

        return f"id:{id_str} {data_str}"
        
