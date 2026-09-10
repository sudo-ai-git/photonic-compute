import sys
sys.path.insert(0, '/home/sudosudo/.hermes/plugins/photonic-logic')
import __init__
import json
import os

# Disable LLM to avoid 429/timeout
os.environ['GEMINI_API_KEY'] = ''
os.environ['GOOGLE_API_KEY'] = ''

print(json.dumps(__init__.tool_photonic_evolve_adder(N=8, iterations=16)))
