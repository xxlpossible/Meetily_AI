import importlib.util
import unittest
from pathlib import Path


PROTOCOL_PATH = Path(__file__).parents[1] / "services" / "audio_frame_protocol.py"


class AudioFrameProtocolTests(unittest.TestCase):
    def test_decodes_capture_identity_sample_position_and_pcm(self):
        spec = importlib.util.spec_from_file_location(
            "audio_frame_protocol_test", PROTOCOL_PATH
        )
        protocol = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(protocol)

        encoded = bytes([
            77, 80, 67, 49,
            0, 1, 2, 3, 4, 5, 6, 7,
            8, 9, 10, 11, 12, 13, 14, 15,
            0, 16, 0, 0, 0, 0, 0, 0,
            1, 0, 254, 255,
        ])

        frame = protocol.decode_meeting_pcm_frame(encoded)

        self.assertEqual(bytes(range(16)), frame.capture_session_id)
        self.assertEqual(4096, frame.start_sample)
        self.assertEqual(b"\x01\x00\xfe\xff", frame.pcm)


if __name__ == "__main__":
    unittest.main()
