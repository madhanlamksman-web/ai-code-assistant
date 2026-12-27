from app.cli import run_cli


class FakeProvider:
    def generate_chat_stream(self, messages):
        assert messages[0]["role"] == "system"
        yield "Short plan: test."


def test_cli_chat_new_and_quit():
    inputs = iter(["Write code", "/new", "/quit"])
    output = []
    run_cli(input_fn=lambda prompt: next(inputs), print_fn=output.append, provider=FakeProvider())
    assert any("Assistant: Short plan: test." in line for line in output)
    assert "New chat started." in output
