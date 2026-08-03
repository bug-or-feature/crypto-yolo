from yolo.model import direction_category

class TestYolo:

    def test_direction_category(self):
        assert direction_category(2.1) == "B"
        assert direction_category(-0.001) == "A"
        assert direction_category(0) == ""

