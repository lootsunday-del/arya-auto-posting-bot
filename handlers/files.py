from aiogram import Router

from services.file_detector import extract_file

router = Router(name="source-files")


@router.channel_post()
async def capture(message, repo):
    values = extract_file(message)
    if values is not None:
        await repo.ingest(values)
