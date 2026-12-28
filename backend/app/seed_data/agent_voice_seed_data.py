"""This file contains the agent voice seed data for the application."""

from sqlmodel import Session, select

from app.models.agent import AgentVoice
from app.services.database import database_service

AGENT_VOICE_NAMES: list[str] = [
    "Achernar",
    "Achird",
    "Algenib",
    "Algieba",
    "Alnilam",
    "Aoede",
    "Autonoe",
    "Callirrhoe",
    "Charon",
    "Despina",
    "Enceladus",
    "Erinome",
    "Fenrir",
    "Gacrux",
    "Iapetus",
    "Kore",
    "Laomedeia",
    "Leda",
    "Orus",
    "Pulcherrima",
    "Puck",
    "Rasalgethi",
    "Sadachbia",
    "Sadaltager",
    "Schedar",
    "Sulafat",
    "Umbriel",
    "Vindemiatrix",
    "Zephyr",
    "Zubenelgenubi",
]


def seed_agent_voice_data() -> None:
    """Seed the agent voice data into the database."""
    with Session(database_service.engine) as session:
        voices_exist = session.exec(select(AgentVoice)).first()
        if voices_exist:
            return
        for voice_name in AGENT_VOICE_NAMES:
            session.add(AgentVoice(voice_name=voice_name))
        session.commit()
