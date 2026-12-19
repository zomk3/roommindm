"""Localized texts for RoomMind's push and sidebar notifications.

HA translates only entity, config and repair strings; a notification text is
built at runtime, so it picks its language from ``hass.config.language`` here.
Languages follow the frontend locales; anything else falls back to English.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

DEFAULT_LANGUAGE = "en"

# key -> language -> (title, message); placeholders are filled with str.format
_TEXTS: dict[str, dict[str, tuple[str, str]]] = {
    "ventilate": {
        "en": (
            "RoomMind: Air the room",
            "Airing dries {room}: outdoor air holds {outdoor} g/m³ of water, indoor air {indoor} g/m³. "
            "Open a window for 5-10 minutes.",
        ),
        "de": (
            "RoomMind: Bitte lüften",
            "Lüften trocknet {room}: Die Außenluft enthält {outdoor} g/m³ Wasser, die Raumluft {indoor} g/m³. "
            "Öffne ein Fenster für 5-10 Minuten.",
        ),
        "fr": (
            "RoomMind : Aérez la pièce",
            "Aérer assèche {room} : l'air extérieur contient {outdoor} g/m³ d'eau, l'air intérieur {indoor} g/m³. "
            "Ouvrez une fenêtre pendant 5 à 10 minutes.",
        ),
        "it": (
            "RoomMind: Arieggia la stanza",
            "Arieggiare asciuga {room}: l'aria esterna contiene {outdoor} g/m³ di acqua, quella interna {indoor} g/m³. "
            "Apri una finestra per 5-10 minuti.",
        ),
    },
    "tank": {
        "en": (
            "RoomMind: Dehumidifier tank full",
            "The dehumidifier in {room} has stopped: its water tank is full.",
        ),
        "de": (
            "RoomMind: Wassertank des Luftentfeuchters voll",
            "Der Luftentfeuchter in {room} hat angehalten: Sein Wassertank ist voll.",
        ),
        "fr": (
            "RoomMind : Réservoir du déshumidificateur plein",
            "Le déshumidificateur de {room} s'est arrêté : son réservoir d'eau est plein.",
        ),
        "it": (
            "RoomMind: Serbatoio del deumidificatore pieno",
            "Il deumidificatore in {room} si è fermato: il serbatoio dell'acqua è pieno.",
        ),
    },
    "mold_risk": {
        "en": (
            "RoomMind: mold risk",
            "Mold risk in {room}: {humidity}% humidity in the room, about {surface}% at the coldest spot of the wall",
        ),
        "de": (
            "RoomMind: Schimmelgefahr",
            "Schimmelgefahr in {room}: {humidity} % Luftfeuchte im Raum, etwa {surface} % an der kältesten "
            "Stelle der Wand",
        ),
        "fr": (
            "RoomMind : risque de moisissure",
            "Risque de moisissure dans {room} : {humidity} % d'humidité dans la pièce, environ {surface} % "
            "à l'endroit le plus froid du mur",
        ),
        "it": (
            "RoomMind: rischio muffa",
            "Rischio muffa in {room}: {humidity}% di umidità nella stanza, circa {surface}% nel punto più "
            "freddo della parete",
        ),
    },
    "mold_risk_critical": {
        "en": (
            "RoomMind: critical mold risk",
            "Mold risk in {room}: {humidity}% humidity in the room, about {surface}% at the coldest spot of the wall",
        ),
        "de": (
            "RoomMind: Kritische Schimmelgefahr",
            "Schimmelgefahr in {room}: {humidity} % Luftfeuchte im Raum, etwa {surface} % an der kältesten "
            "Stelle der Wand",
        ),
        "fr": (
            "RoomMind : risque de moisissure critique",
            "Risque de moisissure dans {room} : {humidity} % d'humidité dans la pièce, environ {surface} % "
            "à l'endroit le plus froid du mur",
        ),
        "it": (
            "RoomMind: rischio muffa critico",
            "Rischio muffa in {room}: {humidity}% di umidità nella stanza, circa {surface}% nel punto più "
            "freddo della parete",
        ),
    },
    "mold_prevention": {
        "en": (
            "RoomMind: mold prevention",
            "Mold prevention in {room}: heating target raised by {delta}",
        ),
        "de": (
            "RoomMind: Schimmelschutz",
            "Schimmelschutz in {room}: Heizziel um {delta} angehoben",
        ),
        "fr": (
            "RoomMind : prévention des moisissures",
            "Prévention des moisissures dans {room} : consigne de chauffage augmentée de {delta}",
        ),
        "it": (
            "RoomMind: prevenzione muffa",
            "Prevenzione muffa in {room}: temperatura di riscaldamento aumentata di {delta}",
        ),
    },
    # Battery of a device (#229); {level} is " (12%)" or empty
    "battery_low": {
        "en": ("RoomMind: battery low", "Battery low: {name} in {room}{level}. Replace it soon."),
        "de": ("RoomMind: Batterie schwach", "Batterie schwach: {name} in {room}{level}. Tausche sie bald."),
        "fr": ("RoomMind : pile faible", "Pile faible : {name} dans {room}{level}. Remplacez-la bientôt."),
        "it": ("RoomMind: batteria scarica", "Batteria scarica: {name} in {room}{level}. Sostituiscila presto."),
    },
    "battery_empty": {
        "en": (
            "RoomMind: battery empty",
            "Battery empty: {name} in {room}{level}. RoomMind can no longer control it.",
        ),
        "de": (
            "RoomMind: Batterie leer",
            "Batterie leer: {name} in {room}{level}. RoomMind kann das Gerät nicht mehr steuern.",
        ),
        "fr": (
            "RoomMind : pile vide",
            "Pile vide : {name} dans {room}{level}. RoomMind ne peut plus le piloter.",
        ),
        "it": (
            "RoomMind: batteria esaurita",
            "Batteria esaurita: {name} in {room}{level}. RoomMind non può più controllarlo.",
        ),
    },
    "battery_unreachable": {
        "en": (
            "RoomMind: battery empty?",
            "{name} in {room} has not responded for over an hour. "
            "If its battery is empty, RoomMind can no longer control it.",
        ),
        "de": (
            "RoomMind: Batterie leer?",
            "{name} in {room} antwortet seit über einer Stunde nicht. "
            "Ist die Batterie leer, kann RoomMind das Gerät nicht mehr steuern.",
        ),
        "fr": (
            "RoomMind : pile vide ?",
            "{name} dans {room} ne répond plus depuis plus d'une heure. "
            "Si sa pile est vide, RoomMind ne peut plus le piloter.",
        ),
        "it": (
            "RoomMind: batteria esaurita?",
            "{name} in {room} non risponde da oltre un'ora. "
            "Se la batteria è esaurita, RoomMind non può più controllarlo.",
        ),
    },
}


def notification_language(hass: HomeAssistant) -> str:
    """Return the supported language for HA's configured one ("de-AT" -> "de")."""
    language = getattr(hass.config, "language", None)
    if not isinstance(language, str):
        return DEFAULT_LANGUAGE
    base = language.lower().replace("_", "-").split("-")[0]
    return base if base in _TEXTS["ventilate"] else DEFAULT_LANGUAGE


def notification_text(hass: HomeAssistant, key: str, **placeholders: object) -> tuple[str, str]:
    """Return (title, message) for *key* in HA's language, placeholders filled in."""
    texts = _TEXTS[key]
    title, message = texts.get(notification_language(hass), texts[DEFAULT_LANGUAGE])
    return title, message.format(**placeholders)
