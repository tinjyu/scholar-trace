from django.core.management.base import BaseCommand

from apps.importing.service import process_import
from apps.extraction.llm import LLMClient


class Command(BaseCommand):
    help = "Process queued chunks from an uploaded conversation export."

    def add_arguments(self, parser):
        parser.add_argument("batch_id", type=str)

    def handle(self, *args, **options):
        client = LLMClient()
        try:
            process_import(options["batch_id"], client=client)
        finally:
            client._client.close()
