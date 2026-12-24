"""Ядро ai-job-hunter: домен (пайплайн, storage, LLM, sources).

Слой не зависит от FastAPI/Next.js; зависимости — только через интерфейсы
(storage, очередь). Заполняется на этапе 2 (перенос scripts/ в core).
"""

__version__ = "0.1.0"
