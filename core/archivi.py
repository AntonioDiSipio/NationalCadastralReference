import shutil
import tempfile
import zipfile
from contextlib import contextmanager


@contextmanager
def apri_zip_annidato(archivio, nome):
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as temporaneo:
        with archivio.open(nome) as sorgente:
            shutil.copyfileobj(sorgente, temporaneo, length=1024 * 1024)
        temporaneo.seek(0)
        with zipfile.ZipFile(temporaneo) as annidato:
            yield annidato
