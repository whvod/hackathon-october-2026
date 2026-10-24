"""Reads the screenshots with a vision model, once, and records what it said so every later run replays it.

schema.py   what the model must return, and the checks that reject anything else
prompt.py   the instructions sent with each image
client.py   the one place that talks to a provider
cache.py    record/replay store keyed by image content
extract.py  asks the model for every screenshot that has no recording yet (python code/vision/extract.py)
usage.py    token and cost accounting for evaluation/usage_report.md
"""
