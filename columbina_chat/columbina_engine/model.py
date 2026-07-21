from __future__ import annotations

import re
from inspect import signature
from pathlib import Path
from typing import Any

from columbina_engine.config import GenerationConfig
from columbina_engine.exceptions import LocalModelGenerationError, LocalModelLoadError, ModelFileNotFoundError


STOP_SEQUENCES = ["\nUser:", "\nAssistant:", "\nColumbina:", "\nYou:", "User:", "Assistant:"]


class LocalLlamaModel:
    def __init__(self, model_path: str | Path, generation: GenerationConfig):
        self.model_path = Path(model_path)
        if not self.model_path.exists():
            raise ModelFileNotFoundError(
                "The configured GGUF model file could not be found.\n\n"
                f"Configured path:\n{self.model_path}"
            )
        try:
            from llama_cpp import Llama

            chat_format = str(generation.chat_format or "auto").strip().lower()
            lora_path = Path(generation.lora_path).expanduser() if generation.lora_path else None
            if lora_path is not None and not lora_path.is_file():
                raise ModelFileNotFoundError(
                    f"The configured Columbina LoRA adapter could not be found:\n{lora_path}"
                )
            llama_kwargs = {
                "model_path": str(self.model_path),
                "n_ctx": generation.context_length,
                "n_gpu_layers": generation.gpu_layers,
                "n_batch": generation.batch_size,
                "n_ubatch": generation.ubatch_size,
                "n_threads": generation.threads,
                "n_threads_batch": generation.threads_batch,
                "seed": generation.seed,
                "verbose": generation.debug_verbose_model_loading,
                **_optional_llama_kwargs(Llama, generation),
            }
            if lora_path is not None:
                llama_kwargs["lora_path"] = str(lora_path)
                llama_kwargs["lora_scale"] = float(generation.lora_scale)
            if chat_format not in {"", "auto", "metadata"}:
                llama_kwargs["chat_format"] = generation.chat_format
            try:
                self._llama = Llama(**llama_kwargs)
            except Exception:
                if not llama_kwargs.get("flash_attn"):
                    raise
                llama_kwargs["flash_attn"] = False
                self._llama = Llama(**llama_kwargs)
            self.flash_attention_enabled = bool(llama_kwargs.get("flash_attn"))
            self.offload_kqv_enabled = bool(llama_kwargs.get("offload_kqv", True))
            self.prompt_cache_mb = max(0, int(generation.prompt_cache_mb))
            self.prompt_cache_enabled = False
            if self.prompt_cache_mb:
                try:
                    from llama_cpp import LlamaRAMCache

                    self._llama.set_cache(
                        LlamaRAMCache(capacity_bytes=self.prompt_cache_mb * 1024 * 1024)
                    )
                    self.prompt_cache_enabled = True
                except (ImportError, AttributeError, TypeError):
                    self.prompt_cache_enabled = False
            metadata = getattr(self._llama, "metadata", {}) or {}
            chat_template = str(metadata.get("tokenizer.chat_template") or "")
            self.embedded_chat_template_detected = bool(metadata.get("tokenizer.chat_template"))
            self.system_role_supported = "only user and assistant roles are supported" not in chat_template.lower()
            self.configured_chat_format = generation.chat_format
            self.lora_path = str(lora_path) if lora_path is not None else None
            self.lora_scale = float(generation.lora_scale)
            # llama-cpp-python 0.3.x does not expose chat-template keyword arguments.
            # Qwen3.5 defaults to thinking mode unless `enable_thinking=False`, so use
            # its official empty-think prefill through the completion API instead.
            self.qwen35_non_thinking_prompt = str(metadata.get("general.architecture") or "").lower() == "qwen35"
        except ModuleNotFoundError as exc:
            if exc.name == "llama_cpp":
                raise LocalModelLoadError(
                    "llama-cpp-python is not installed in this virtual environment.\n\n"
                    "Run:\n"
                    "pip install \"llama-cpp-python>=0.3,<0.4\" "
                    "--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/vulkan "
                    "--only-binary=:all:\n\n"
                    "Then run the terminal again."
                ) from exc
            raise
        except Exception as exc:
            raise LocalModelLoadError(
                "The GGUF model could not be loaded.\n\n"
                "Try reducing gpu_layers, context_length, or batch_size.\n\n"
                f"Underlying error: {type(exc).__name__}: {exc}"
            ) from exc

    def generate(self, messages: list[dict], generation: GenerationConfig) -> str:
        try:
            if self.qwen35_non_thinking_prompt:
                result = self._llama.create_completion(
                    prompt=_qwen35_non_thinking_prompt(self._messages_for_model(messages)),
                    temperature=generation.temperature,
                    top_p=generation.top_p,
                    top_k=generation.top_k,
                    min_p=generation.min_p,
                    repeat_penalty=generation.repeat_penalty,
                    max_tokens=generation.max_new_tokens,
                    seed=None if generation.seed == -1 else generation.seed,
                    stop=[*STOP_SEQUENCES, "<|im_end|>", "<|im_start|>"],
                )
                return _extract_completion_text(result)
            result = self._llama.create_chat_completion(
                messages=self._messages_for_model(messages),
                temperature=generation.temperature,
                top_p=generation.top_p,
                top_k=generation.top_k,
                min_p=generation.min_p,
                repeat_penalty=generation.repeat_penalty,
                max_tokens=generation.max_new_tokens,
                seed=None if generation.seed == -1 else generation.seed,
                stop=STOP_SEQUENCES,
            )
            return _extract_chat_text(result)
        except Exception as chat_exc:
            raise LocalModelGenerationError("Local model generation failed.") from chat_exc

    def generate_stream(self, messages: list[dict], generation: GenerationConfig):
        try:
            if self.qwen35_non_thinking_prompt:
                events = self._llama.create_completion(
                    prompt=_qwen35_non_thinking_prompt(self._messages_for_model(messages)),
                    temperature=generation.temperature,
                    top_p=generation.top_p,
                    top_k=generation.top_k,
                    min_p=generation.min_p,
                    repeat_penalty=generation.repeat_penalty,
                    max_tokens=generation.max_new_tokens,
                    seed=None if generation.seed == -1 else generation.seed,
                    stop=[*STOP_SEQUENCES, "<|im_end|>", "<|im_start|>"],
                    stream=True,
                )
                for text in _filter_thinking_stream(events):
                    if text:
                        yield text
                return
            events = self._llama.create_chat_completion(
                messages=self._messages_for_model(messages),
                temperature=generation.temperature,
                top_p=generation.top_p,
                top_k=generation.top_k,
                min_p=generation.min_p,
                repeat_penalty=generation.repeat_penalty,
                max_tokens=generation.max_new_tokens,
                seed=None if generation.seed == -1 else generation.seed,
                stop=STOP_SEQUENCES,
                stream=True,
            )
            for text in _filter_thinking_stream(events):
                if text:
                    yield text
        except Exception as chat_exc:
            raise LocalModelGenerationError("Local model streaming failed.") from chat_exc

    def debug_info(self) -> dict:
        return {
            "configured_chat_format": getattr(self, "configured_chat_format", None),
            "embedded_chat_template_detected": getattr(self, "embedded_chat_template_detected", None),
            "system_role_supported": getattr(self, "system_role_supported", None),
            "flash_attention_enabled": getattr(self, "flash_attention_enabled", None),
            "offload_kqv_enabled": getattr(self, "offload_kqv_enabled", None),
            "prompt_cache_enabled": getattr(self, "prompt_cache_enabled", False),
            "prompt_cache_mb": getattr(self, "prompt_cache_mb", 0),
            "lora_path": getattr(self, "lora_path", None),
            "lora_scale": getattr(self, "lora_scale", None),
            "qwen35_non_thinking_prompt": getattr(self, "qwen35_non_thinking_prompt", None),
        }

    def _messages_for_model(self, messages: list[dict]) -> list[dict]:
        if getattr(self, "system_role_supported", True):
            return messages

        system_parts = [str(message.get("content") or "").strip() for message in messages if message.get("role") == "system"]
        rest = [dict(message) for message in messages if message.get("role") != "system"]
        system_text = "\n\n".join(part for part in system_parts if part).strip()
        if not system_text:
            return rest
        if not rest:
            return [{"role": "user", "content": system_text}]
        for index in range(len(rest) - 1, -1, -1):
            if rest[index].get("role") != "user":
                continue
            current = str(rest[index].get("content") or "").strip()
            rest[index]["content"] = (
                f"{system_text}\n\n"
                "Internal instruction: answer the following user message only as Columbina, "
                "with no labels, no assistant framing, and no out-of-character explanation.\n\n"
                f"User message:\n{current}"
            )
            return rest
        return [{"role": "user", "content": system_text}, *rest]


class MockLocalModel:
    def __init__(self, response: str | list[str] = "I am here. Tell me what has been on your mind."):
        self.responses = response if isinstance(response, list) else [response]
        self.calls: list[dict[str, Any]] = []
        self.configured_chat_format = "mistral-instruct"
        self.embedded_chat_template_detected = True
        self.system_role_supported = True

    def generate(self, messages: list[dict], generation: GenerationConfig) -> str:
        self.calls.append({"messages": messages, "generation": generation.to_dict()})
        index = min(len(self.calls) - 1, len(self.responses) - 1)
        return self.responses[index]

    def generate_stream(self, messages: list[dict], generation: GenerationConfig):
        text = self.generate(messages, generation)
        for word in text.split(" "):
            yield word + " "

    def debug_info(self) -> dict:
        return {
            "configured_chat_format": self.configured_chat_format,
            "embedded_chat_template_detected": self.embedded_chat_template_detected,
            "system_role_supported": self.system_role_supported,
        }


class MalformedLocalModel:
    def generate(self, messages: list[dict], generation: GenerationConfig):
        return {"not": "a string"}


def _filter_thinking_stream(events):
    """Remove Qwen-style <think>...</think> spans before text reaches TTS."""
    suppressing = False
    pending = ""
    marker_keep = len("</think>") - 1
    for event in events:
        pending += _extract_stream_text(event)
        while pending:
            lowered = pending.lower()
            if suppressing:
                end = lowered.find("</think>")
                if end == -1:
                    pending = pending[-marker_keep:]
                    break
                pending = pending[end + len("</think>") :]
                suppressing = False
                continue
            start = lowered.find("<think>")
            if start == -1:
                keep = _partial_marker_suffix(pending, "<think>")
                emit = pending[:-keep] if keep else pending
                pending = pending[-keep:] if keep else ""
                if emit:
                    yield emit
                break
            before = pending[:start]
            if before:
                yield before
            pending = pending[start + len("<think>") :]
            suppressing = True


def _partial_marker_suffix(text: str, marker: str) -> int:
    lowered = text.lower()
    marker = marker.lower()
    max_len = min(len(lowered), len(marker) - 1)
    for length in range(max_len, 0, -1):
        if marker.startswith(lowered[-length:]):
            return length
    return 0


def _extract_chat_text(result: Any) -> str:
    try:
        text = result["choices"][0]["message"]["content"]
    except Exception as exc:
        raise LocalModelGenerationError(f"Malformed chat completion result: {result!r}") from exc
    return _clean_text(text)


def _extract_completion_text(result: Any) -> str:
    try:
        text = result["choices"][0]["text"]
    except Exception as exc:
        raise LocalModelGenerationError(f"Malformed completion result: {result!r}") from exc
    if not isinstance(text, str):
        raise LocalModelGenerationError(f"Completion text was not a string: {text!r}")
    return _clean_text(text)


def _qwen35_non_thinking_prompt(messages: list[dict]) -> str:
    """Render Qwen3.5 ChatML with its documented non-thinking assistant prefill."""
    turns = []
    for message in messages:
        role = str(message.get("role") or "").strip().lower()
        if role not in {"system", "user", "assistant"}:
            continue
        content = str(message.get("content") or "").replace("\x00", "").strip()
        turns.append(f"<|im_start|>{role}\n{content}\n<|im_end|>\n")
    turns.append("<|im_start|>assistant\n<think>\n\n</think>\n\n")
    return "".join(turns)


def _extract_stream_text(event: Any) -> str:
    try:
        choice = event["choices"][0]
    except Exception as exc:
        raise LocalModelGenerationError(f"Malformed streaming chat completion event: {event!r}") from exc
    delta = choice.get("delta") or {}
    text = delta.get("content")
    if text is None:
        text = choice.get("text", "")
    if not isinstance(text, str):
        return ""
    return text


def _optional_llama_kwargs(llama_cls: Any, generation: GenerationConfig) -> dict[str, Any]:
    supported = set(signature(llama_cls).parameters)
    options = {
        "flash_attn": bool(generation.flash_attention),
        "offload_kqv": bool(generation.offload_kqv),
        "use_mmap": bool(generation.use_mmap),
        "use_mlock": bool(generation.use_mlock),
    }
    return {key: value for key, value in options.items() if key in supported}


def _clean_text(text: Any) -> str:
    if not isinstance(text, str):
        raise LocalModelGenerationError("Model response was not a string.")
    text = text.strip()
    text = _strip_thinking_text(text)
    for marker in ["</s>", "[/INST]", "Columbina:", "Assistant:"]:
        if text.startswith(marker):
            text = text[len(marker) :].strip()
    if not text:
        raise LocalModelGenerationError("Model returned an empty response.")
    return text


def _strip_thinking_text(text: str) -> str:
    lowered = text.lower()
    if "<think>" in lowered and "</think>" in lowered:
        text = re.sub(r"(?is)<think>.*?</think>\s*", "", text).strip()
    elif "</think>" in lowered:
        text = re.sub(r"(?is)^.*?</think>\s*", "", text).strip()
    return re.sub(r"(?is)</?think>", "", text).strip()
