"""Chat with local Ollama if available, else Azure if configured, else Hugging Face."""
from functools import lru_cache
from urllib.parse import urlsplit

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


def _azure_base_url():
    """The resource's v1 URL, whatever path the .env endpoint ends with."""
    endpoint = config.env("AZURE_OPENAIENDPOINT") or config.env("AZURE_ENDPOINT")
    if not endpoint:
        return ""
    parts = urlsplit(endpoint)
    if parts.scheme != "https" or not parts.netloc:
        raise SystemExit("The Azure endpoint must be a full https:// URL")
    return f"https://{parts.netloc}/openai/v1/"


@lru_cache(maxsize=1)
def backend():
    """Return ("ollama", "azure" or "hf", model name). Decided once per run."""
    models = config.load("pipeline")["models"]
    if _has_local(models["llm"]):
        print(f"Using local Ollama model {models['llm']}")
        return "ollama", models["llm"]
    if config.env("AZURE_KEY") and _azure_base_url():
        deployment = config.env("AZURE_DEPLOYMENT")
        if not deployment:
            raise SystemExit("Set AZURE_DEPLOYMENT in .env to your model deployment name")
        print(f"No local model found, using Azure deployment {deployment}")
        return "azure", deployment
    if not config.env("HF_TOKEN"):
        raise SystemExit(f"No local model: start Ollama and pull {models['llm']}, "
                         "or set the Azure keys or HF_TOKEN in .env")
    print(f"No local model found, using Hugging Face model {models['hf_llm']}")
    return "hf", models["hf_llm"]


def _azure_chat(model, messages, response_format, seed):
    import openai
    client = openai.OpenAI(api_key=config.env("AZURE_KEY"), base_url=_azure_base_url(),
                           timeout=120, max_retries=5)   # retries cover rate limits
    request = {"model": model, "messages": messages, "temperature": 0}
    if seed is not None:
        request["seed"] = seed
    if response_format:
        request["response_format"] = response_format
    try:
        try:
            reply = client.chat.completions.create(**request)
        except openai.BadRequestError as error:
            if "temperature" not in str(error):
                raise
            del request["temperature"]   # reasoning models only take the default
            reply = client.chat.completions.create(**request)
    except openai.OpenAIError as error:
        raise SystemExit(f"Azure request failed: {error}")
    return reply.choices[0].message.content or ""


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

    response_format = {"type": "json_schema",
                       "json_schema": {"name": "reply", "schema": schema}} if schema else None
    if kind == "azure":
        return _azure_chat(model, messages, response_format, seed)

    from huggingface_hub import InferenceClient
    client = InferenceClient(api_key=config.env("HF_TOKEN"), timeout=120)
    try:
        reply = client.chat_completion(
            messages=messages, model=model, temperature=0, seed=seed, max_tokens=4096,
            response_format=response_format,
            extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    except Exception as error:
        raise SystemExit(f"Hugging Face request failed: {error}")
    return reply.choices[0].message.content or ""
