"""Chat with the local Ollama model if it is available, else with Hugging Face."""
from functools import lru_cache

from . import config


def _ollama_client(**kwargs):
    import ollama
    return ollama.Client(host=config.env("OLLAMA_HOST", "http://localhost:11434"), **kwargs)


def _has_local(model):
    """True when Ollama answers and the model has been pulled."""
    try:
        _ollama_client(timeout=5).show(model)
        return True
    except Exception:   # not installed, not running, or model not pulled
        return False


@lru_cache(maxsize=1)
def backend():
    """Return ("ollama" or "hf", model name). Decided once per run."""
    models = config.load("pipeline")["models"]
    if _has_local(models["llm"]):
        print(f"Using local Ollama model {models['llm']}")
        return "ollama", models["llm"]
    if not config.env("HF_TOKEN"):
        raise SystemExit(f"No local model: start Ollama and pull {models['llm']}, "
                         "or set HF_TOKEN in the environment or .env")
    print(f"No local model found, using Hugging Face model {models['hf_llm']}")
    return "hf", models["hf_llm"]


def chat(prompt, schema=None, seed=None, num_ctx=None):
    """Send one user message and return the reply text. schema asks for JSON."""
    kind, model = backend()
    messages = [{"role": "user", "content": prompt}]
    if kind == "ollama":
        options = {"temperature": 0}
        if seed is not None:
            options["seed"] = seed
        if num_ctx:
            options["num_ctx"] = num_ctx
        return _ollama_client().chat(model=model, messages=messages, format=schema,
                                     think=False, options=options).message.content

    from huggingface_hub import InferenceClient
    client = InferenceClient(api_key=config.env("HF_TOKEN"), timeout=120)
    response_format = {"type": "json_schema",
                       "json_schema": {"name": "reply", "schema": schema}} if schema else None
    try:
        reply = client.chat_completion(
            messages=messages, model=model, temperature=0, seed=seed, max_tokens=4096,
            response_format=response_format,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    except Exception as error:
        raise SystemExit(f"Hugging Face request failed: {error}")
    return reply.choices[0].message.content or ""
