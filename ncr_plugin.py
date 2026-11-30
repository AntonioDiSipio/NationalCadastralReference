# ncr/ncr_plugin.py

import os
from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtWidgets import QMessageBox
from qgis.PyQt.QtGui import QAction, QIcon # noqa
from qgis.core import Qgis, QgsMessageLog, QgsVectorLayer, QgsFeatureRequest, NULL
from qgis.utils import iface

from .core.parser import parse_ncr, is_riga_spuria
from .core.belfiore import MAPPA_COMUNI
from .gui.dialog_filtro import DialogFiltroCatastoAvanzato
from .processing.extractor_feature import ottieni_layer_memoria_esistenti, esegui_estrazione, formatta_scarti
from .processing.extractor_gml import (assicura_download_regione, costruisci_layer_da_zip_regionale,
                                       crea_progress, aggiorna_progress, ProcessoAnnullato)

def leggi_record_filtri(source_layer, progress=None):
    aggiorna_progress(progress, "Lettura dei filtri del layer selezionato...", None, 0)
    idx_inp = source_layer.fields().lookupField("INSPIREID_LOCALID")
    if idx_inp == -1:
        raise ValueError("Il layer selezionato non contiene il campo INSPIREID_LOCALID.")
    richiesta = QgsFeatureRequest()
    try:
        richiesta.setFlags(QgsFeatureRequest.Flag.NoGeometry)
    except AttributeError:
        richiesta.setFlags(QgsFeatureRequest.NoGeometry)
    record = []
    for i, feat in enumerate(source_layer.getFeatures(richiesta)):
        if i and i % 200 == 0:
            aggiorna_progress(progress, f"Lettura filtri: {i} elementi esaminati...", None, 0)
        if is_riga_spuria(feat):
            continue
        parsed = parse_ncr(feat[idx_inp])
        if parsed and parsed.get("is_valid"):
            record.append(parsed)
    aggiorna_progress(progress, "Lettura dei filtri completata.", None, 0)
    return record

class NCRPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None

    def initGui(self):
        icon_path = os.path.join(os.path.dirname(__file__), 'icon.png')
        self.action = QAction(QIcon(icon_path), "Estrai dati catastali ncr", self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addPluginToMenu("ncr", self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        self.iface.removePluginMenu("ncr", self.action)
        self.iface.removeToolBarIcon(self.action)

    def run(self):
        try:
            if not MAPPA_COMUNI:
                self.iface.messageBar().pushMessage(
                    "ncr", "Dati dei comuni non disponibili: alcuni attributi territoriali potrebbero mancare. "
                    "Verificare la connessione e il log ncr.", Qgis.Warning, 10)
            # Nessuna esclusione: nel Modulo A anche il layer attivo può essere una destinazione valida
            layers_target = ottieni_layer_memoria_esistenti("")
            dialog = DialogFiltroCatastoAvanzato([], layers_target, self.iface.mainWindow(), leggi_record_filtri)
            
            if dialog.exec() == 1:
                sorgente_info = dialog.get_sorgente_info()
                filtri = dialog.get_filtri()

                if sorgente_info["tipo"] == "MODULO_A":
                    zip_filename = sorgente_info["zip_filename"]
                    codice_comune = sorgente_info["codice_comune"]
                    nome_layer = sorgente_info.get("nome_layer")

                    if not codice_comune or "---" in str(codice_comune):
                        raise Exception("Selezionare un Comune valido per il Modulo A!")

                    gpkg_path = filtri.get("gpkg_path")
                    progress = crea_progress(self.iface.mainWindow())
                    try:
                        file_zip_regione = assicura_download_regione(zip_filename, progress)
                        target_layer = filtri.get("target_layer")
                        target_layer_fogli = filtri.get("target_layer_fogli")
                        _, report = costruisci_layer_da_zip_regionale(
                            file_zip_regione, codice_comune, nome_layer, gpkg_path, target_layer, target_layer_fogli,
                            progress, provincia=sorgente_info.get("provincia")
                        )
                    except ProcessoAnnullato:
                        self.iface.messageBar().pushMessage(
                            "ncr", "Operazione annullata prima del salvataggio. Nessun dato salvato.",
                            Qgis.Warning, 8)
                        return
                    finally:
                        progress.close()
                    if target_layer:
                        intestazione = f"Aggiornamento del layer '{target_layer.name()}' completato."
                    else:
                        intestazione = f"Layer '{nome_layer}' creato con successo."
                    righe = [
                        intestazione,
                        "",
                        f"File GML elaborati: {report['file_gml']}",
                        f"Particelle lette: {report['lette']}",
                        f"Scartate (senza riferimento): {report['senza_riferimento']}",
                        f"Perimetri fogli di mappa trovati: {report['fogli_mappa']}",
                        f"Fogli scartati (riferimento non valido): {report['fogli_non_validi']}",
                        f"Scartate (riferimento non valido): {report['non_valide']}",
                        f"Valide: {report['valide']}",
                    ]
                    if target_layer:
                        righe.append(f"Già presenti (ignorate): {report['duplicate']}")
                    righe.append(f"Aggiunte: {report['aggiunte']}")
                    if report.get("layer_fogli"):
                        righe.append("")
                        righe.append(f"Fogli di mappa - layer '{report['layer_fogli']}'")
                        if target_layer_fogli:
                            righe.append(f"Già presenti (ignorati): {report['fogli_duplicati']}")
                        righe.append(f"Aggiunti: {report['fogli_aggiunti']}")
                        righe.append(f"Totale nel layer fogli: {report['fogli_totale']}")
                        righe.append("")
                    righe.append(f"Scartate per errore: {len(report['scarti'])}")
                    if report["layer_totale"] is not None:
                        righe.append(f"Totale nel layer di destinazione: {report['layer_totale']}")
                    messaggio = "\n".join(righe)
                    if report["scarti"]:
                        QgsMessageLog.logMessage(
                            "Scartate per errore:\n" + "\n".join(f"{r}: {m}" for r, m in report["scarti"]),
                            "ncr", Qgis.Warning)
                    QgsMessageLog.logMessage(messaggio, "ncr", Qgis.Info)
                    box = QMessageBox(QMessageBox.Icon.Information, "Modulo A Completato", messaggio, parent=self.iface.mainWindow())
                    if report["scarti"]:
                        box.setDetailedText(formatta_scarti(report["scarti"]))
                    box.exec()

                elif sorgente_info["tipo"] == "MODULO_B":
                    # MODULO B: Lavora sul layer attivo.
                    active_layer = self.iface.activeLayer()
                    if not active_layer or not isinstance(active_layer, QgsVectorLayer):
                        raise Exception("MODULO B: Nessun layer vettoriale/WFS selezionato in QGIS. Selezionare prima il layer attivo a schermo.")
                    esegui_estrazione(active_layer, filtri)

        except Exception as e:
            import traceback
            messaggio_errore = f"Si è verificato un errore: {str(e)}"
            QgsMessageLog.logMessage(f"{messaggio_errore}\n{traceback.format_exc()}", "ncr", Qgis.MessageLevel.Critical)
            QMessageBox.critical(self.iface.mainWindow(), "Errore Plugin ncr", messaggio_errore)