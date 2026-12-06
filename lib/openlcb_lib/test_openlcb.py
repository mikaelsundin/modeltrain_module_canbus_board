import openlcb

def send(canMessage):
    print(canMessage)

address = openlcb.Address('05.01.01.01.8C.00')



node = openlcb.SimpleNode(address, send)

#node.process()
