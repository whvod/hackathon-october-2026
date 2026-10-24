"""The smallest useful model call, with nothing around it. Read this first, then vision/client.py.

    python code/vision/hello.py                  ask a text question
    python code/vision/hello.py path/to/shot.png ask about an image

Needs GEMINI_API_KEY in the environment or in an uncommitted .env file (see README, "Reading the screenshots").
"""
import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from google import genai  # noqa: E402 - the SDK is a thin wrapper that sends HTTPS requests

from contract import ROOT  # noqa: E402
from vision.client import DEFAULT_MODEL, api_key_problem, load_env_file  # noqa: E402

ENV_FILE = ROOT / ".env"

load_env_file(ENV_FILE)  # copies GEMINI_API_KEY from the .env file into the environment
if problem := api_key_problem(ENV_FILE):
    sys.exit(problem)
client = genai.Client()  # finds the key in the environment, so it never appears in code

# A request is a model name plus a list of parts. Text goes in as text; an image goes in as base64 text.
parts = [{"type": "text", "text": "Explain in two sentences what a token is, for someone new to language models."}]
if len(sys.argv) > 1:
    image = Path(sys.argv[1])
    mime_type = "image/jpeg" if image.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    parts = [
        {"type": "text", "text": "Describe this screenshot in two sentences."},
        {"type": "image", "mime_type": mime_type, "data": base64.b64encode(image.read_bytes()).decode("ascii")},
    ]

interaction = client.interactions.create(model=DEFAULT_MODEL, input=parts, store=False)  # store=False: keep nothing

print(interaction.output_text)  # what the model said
used = interaction.usage  # what it cost: you pay per input token and per output token
print(f"\n{used.total_input_tokens} tokens in, {used.total_output_tokens} out ({DEFAULT_MODEL})")
