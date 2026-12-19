"""Remote group readiness goes through the realm. The legacy offline host cannot arbitrate it."""
from network.msg_id import MsgId
from network.packet_handler import PacketHandler, packet_handler
from proto import net_pb2 as pb


@packet_handler(MsgId.GenericSceneAReq)
class Handler(PacketHandler):
    # The PC bridge forwards only registered requests. Only an offline Python
    # host ever calls handle(). Both online and local Rust realms own readiness.
    def handle(self, session, data, packet_id):
        request = pb.GenericSceneAReq.FromString(data)
        reply = pb.GenericSceneARsp(status=pb.StatusCode_FAIL, generic_msg_id=request.generic_msg_id)
        session.send(MsgId.GenericSceneARsp, reply, packet_id)
