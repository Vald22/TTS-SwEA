"""Client Gemini REST pentru conversații scurte, cu istoric numai în memorie."""

import re

import requests


DEFAULT_MODEL = "gemini-3.5-flash-lite"


class GeminiError(RuntimeError):
    """Eroare afișabilă fără cheie sau corpul răspunsului HTTP."""


class GeminiChat:
    def __init__(self, api_key: str, model: str = DEFAULT_MODEL, thinking_level: str = "low"):
        self.api_key = api_key.strip()
        self.model = model.strip()
        if not self.api_key or self.api_key == "cheia_ta_aici":
            raise GeminiError(
                "Lipsește GEMINI_API_KEY. Creează o cheie la "
                "https://aistudio.google.com/apikey și introdu-o în .env."
            )
        if not re.fullmatch(r"[A-Za-z0-9._-]+", self.model):
            raise GeminiError("GEMINI_MODEL trebuie să fie un ID de model, fără URL sau models/.")
        self.thinking_level = thinking_level.strip().lower()
        if self.thinking_level not in {"low", "medium", "high", "auto"}:
            raise GeminiError("GEMINI_THINKING_LEVEL trebuie să fie low, medium, high sau auto.")
        self.history = []

    def send(self, text: str) -> str:
        text = text.strip()
        if not text:
            raise GeminiError("Nu există text de trimis către Gemini.")
        contents = self.history + [{"role": "user", "parts": [{"text": text}]}]
        generation_config = {"maxOutputTokens": 2048}
        # 3.8 Flash permite low/medium/high; alte modele își păstrează setările
        # native, pentru a nu trimite parametri incompatibili sau mai lenți.
        if self.model == "gemini-3.8-flash" and self.thinking_level != "auto":
            generation_config["thinkingConfig"] = {"thinkingLevel": self.thinking_level}
        try:
            response = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent",
                headers={"x-goog-api-key": self.api_key},
                json={
                    "systemInstruction": {"parts": [{"text": (
                        "Ești un asistent conversațional pentru o demonstrație. "
                        "Răspunde în română, de regulă în 1-3 propoziții scurte. "
                        "Oferă un răspuns mai detaliat atunci când utilizatorul îl cere. "
                        "Folosește text simplu, potrivit pentru rostire, fără introduceri repetitive."
                    )}]},
                    "contents": contents,
                    "generationConfig": generation_config,
                },
                timeout=(5, 120),
            )
        except requests.Timeout:
            raise GeminiError("Gemini nu a răspuns la timp. Încearcă din nou.") from None
        except requests.RequestException:
            raise GeminiError("Nu pot contacta Gemini. Verifică legătura la internet.") from None

        if response.status_code != 200:
            hints = {
                400: "Verifică cheia API și modelul ales în Google AI Studio.",
                401: "Cheia API nu este validă. Verifică GEMINI_API_KEY.",
                403: "Acces refuzat. Verifică cheia, proiectul și disponibilitatea regională.",
                404: "Model indisponibil. Alege un model accesibil în GEMINI_MODEL.",
                429: "Cotă Gemini depășită. Așteaptă și verifică limitele proiectului Free în AI Studio.",
            }
            hint = hints.get(response.status_code, "Serviciul Gemini a eșuat. Încearcă mai târziu.")
            raise GeminiError(f"Gemini HTTP {response.status_code}: {hint}")

        try:
            result = response.json()
            candidate = result["candidates"][0]
            content = candidate["content"]
            parts = content["parts"]
            if not isinstance(parts, list):
                raise TypeError
            reply = "".join(
                part["text"] for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
                and not part.get("thought")
            ).strip()
        except (ValueError, KeyError, IndexError, TypeError):
            raise GeminiError(
                "Gemini nu a returnat un răspuns text valid; replica poate fi blocată sau incompletă."
            ) from None
        if candidate.get("finishReason") not in (None, "STOP", "MAX_TOKENS") or not reply:
            raise GeminiError("Gemini nu a furnizat un răspuns utilizabil. Reformulează replica.")

        # Păstrăm semnăturile furnizate de API și cel mult 10 schimburi reușite.
        # O cerere eșuată nu modifică istoricul conversației.
        self.history = (contents + [{"role": "model", "parts": parts}])[-20:]
        return reply
