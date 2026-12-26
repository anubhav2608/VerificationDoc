from extractors.base import ExtractionError, Extractor, ExtractorUnavailable
from extractors.claude import PROMPT_VERSION, ClaudeExtractor
from extractors.label import LabelExtractor


def make_extractor(name: str):
    """Build a live extractor by name ('gemini' or 'claude'). Reads keys from the environment or a .env file.

    Raises ExtractorUnavailable if the provider cannot start (for example, no API key).
    """
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        pass
    if name == "gemini":
        from extractors.gemini import GeminiExtractor
        return GeminiExtractor()
    if name == "claude":
        import os
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise ExtractorUnavailable("No Anthropic API key found. Set ANTHROPIC_API_KEY.")
        return ClaudeExtractor()
    raise ValueError(f"unknown extractor '{name}' (use 'gemini' or 'claude')")


__all__ = ["ExtractionError", "Extractor", "ExtractorUnavailable", "ClaudeExtractor", "LabelExtractor",
           "make_extractor", "PROMPT_VERSION"]
