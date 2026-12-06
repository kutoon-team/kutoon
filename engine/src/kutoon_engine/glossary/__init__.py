"""Series glossary: character names, terms and forms of address, extracted with DeepSeek.

Design borrowed from novel_translate's `web/cast.py` ("边翻边认"):
- each chapter sends only the *known* glossary plus this chapter's text, and the model reports
  only what is new (new people, genders it can now tell, new aliases, new terms, addresses);
- a name is fixed the first time a character appears and afterwards only a person changes it;
- translation later injects only the entries that occur in the text being translated;
- every chapter also gets a minors safety check; a hit blocks translation of that chapter.
"""

from kutoon_engine.glossary.store import GlossaryStore, chapter_key, series_root

__all__ = ["GlossaryStore", "chapter_key", "series_root"]
