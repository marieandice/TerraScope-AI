"""Round-trip tests for primary-class Word reviews in an isolated database."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest
from zipfile import ZipFile

from docx import Document
from PIL import Image

from backend.main import app
from backend.config import PHILIPPINE_MODEL_ID
from backend.studio_jobs import StudioWorker
from backend.studio_store import StudioStore, encode, image_fingerprints
from tests.staff_fixture import staff_client

OFFLINE = "/api/studio/offline"


def cards(document):
    return [cell for table in document.tables for row in table.rows for cell in row.cells
            if cell.paragraphs[0].text.startswith("Image No.")]


def set_field(cell, field, text):
    paragraph = next(p for p in cell.paragraphs if p.text.startswith(field + ":"))
    paragraph.runs[-1].text = text


def edited_document(doc):
    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


class WordReviewTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = StudioStore(Path(directory.name))
        app.state.studio_store = self.store
        self.worker = StudioWorker(self.store, app.state)
        app.state.studio_worker = self.worker
        self.worker.start()
        self.addCleanup(self.worker.stop)
        self.client = staff_client(app, Path(directory.name) / "auth.sqlite3", "Ryvin")
        self.addCleanup(self.client.close)

    def seed(self, number):
        job = self.store.create_job("Primary review fixtures", "import", {})
        with self.store.connect(write=True) as db:
            for index in range(number):
                identifier = f"fixture-{index:03}"
                buffer = BytesIO()
                Image.new("RGB", (64,64), (index,index,255-index)).save(buffer,"PNG")
                content = buffer.getvalue()
                self.store.store_patch(db, job, {"patch_id":identifier,"filename":identifier+".png"},
                                       content,image_fingerprints(content))
            db.execute("UPDATE jobs SET status='completed' WHERE id=?", (job,))
            db.execute("UPDATE patches SET created='2026-01-01T00:00:00Z' WHERE job=?", (job,))

    def call(self, method, url, status=200, **options):
        response = self.client.request(method,url,**options)
        self.assertEqual(response.status_code,status,response.text[:350])
        return response

    def export(self, quantity, **options):
        job = self.call("POST",OFFLINE+"/exports",202,json={"reviewer":"Ryvin","quantity":quantity,**options}).json()["id"]
        deadline = monotonic()+12
        while monotonic()<deadline:
            result = self.call("GET",f"/api/studio/jobs/{job}").json()
            if result["status"]!="running":
                break
            sleep(.05)
        self.assertEqual(result["status"],"completed",result)
        return self.call("GET",f"/api/studio/jobs/{job}/artifact").content

    def upload(self, content, status=201):
        data = self.call("POST",OFFLINE+"/imports",status,data={"reviewer":"Jhanna"},
                         files={"file":("Review.docx",content)}).json()
        return OFFLINE+"/imports/"+data["id"] if status==201 else data

    def patch(self, identifier):
        return self.call("GET","/api/studio/patches",params={"search":identifier}).json()["rows"][0]

    def online(self, identifier, label):
        self.call("POST","/api/studio/review",json={"ids":[identifier],"reviewer":"Ryvin",
                  "review_status":"Accepted","human_verified_label":label})

    def test_export_import_conflicts_and_batch_undo(self):
        self.seed(7)
        self.online("fixture-002","Highway")
        doc = Document(BytesIO(self.export(7,status="all",assign=True)))
        for index,cell in enumerate(cards(doc)):
            self.assertEqual(cell.paragraphs[2].text,f"Patch ID: fixture-{index:03}")
        for index,label in ((0,"2"),(1,"  permanent crop "), (2,"Forest"), (3,"Forest, River")):
            set_field(cards(doc)[index],"Primary classification",label)
        set_field(cards(doc)[4],"Status","Uncertain")
        set_field(cards(doc)[6],"Status","Further Review")
        set_field(cards(doc)[6],"Patch ID","")
        self.online("fixture-002","Industrial")
        batch = self.upload(edited_document(doc))
        rows = self.call("GET",batch).json()["rows"]
        self.assertEqual(rows[0]["original"],"Forest")
        self.assertEqual(rows[1]["remapped"],"Cropland")
        self.assertTrue(rows[2]["conflict"])
        self.assertIn("one primary",rows[3]["problems"][0])
        self.assertTrue(rows[4]["valid"])
        self.assertEqual(rows[5]["proposed"],"Pending")
        self.assertIn("Missing patch ID.",rows[6]["problems"])
        self.assertIsNone(self.patch("fixture-000")["human_verified_label"])
        self.online("fixture-002","SeaLake")
        self.call("POST",batch+"/confirm",422,json={"decisions":[{"number":2,"version":rows[2]["version"]}]})
        self.assertIsNone(self.patch("fixture-000")["human_verified_label"])
        outcome = self.call("POST",batch+"/confirm",json={}).json()
        self.assertEqual(outcome["imported"],3)
        self.assertEqual(self.patch("fixture-000")["human_verified_label"],"Forest")
        self.assertEqual(self.patch("fixture-001")["remapped_landcover_label"],"Cropland")
        self.assertEqual(self.patch("fixture-002")["human_verified_label"],"SeaLake")
        self.assertEqual(self.patch("fixture-004")["review_status"],"Uncertain")
        self.assertIsNone(self.patch("fixture-004")["human_verified_label"])
        app.state.studio_store = StudioStore(self.store.root)
        batch_id = batch.rsplit("/",1)[1]
        batch_info = self.call("GET",OFFLINE+"/review-batches").json()["batches"][0]
        self.assertEqual((batch_info["patch_count"],batch_info["id"]),(3,batch_id))
        query = {"word_batch":batch_id,"sort":"word"}
        patches = self.call("GET","/api/studio/patches",params=query).json()["rows"]
        self.assertEqual([p["patch_id"] for p in patches],["fixture-000","fixture-001","fixture-004"])
        self.online("fixture-000","River")
        outcome = self.call("POST",batch+"/undo").json()
        self.assertEqual((outcome["undone"],outcome["later_edits"]),(2,1))
        self.assertEqual(self.patch("fixture-000")["human_verified_label"],"River")
        self.assertIsNone(self.patch("fixture-001")["human_verified_label"])

    def test_word_layouts_and_legacy_template_rejection(self):
        self.seed(101)
        for size in (20,30,40,50):
            raw = self.export(51,per_page=size)
            doc = Document(BytesIO(raw))
            self.assertTrue(doc.sections[0].page_width>doc.sections[0].page_height)
            self.assertEqual(len(doc.inline_shapes),51)
            self.assertEqual(len(cards(doc)),51)
            set_field(cards(doc)[0],"Primary classification","0")
            batch = self.upload(edited_document(doc))
            self.assertEqual(self.call("GET",batch).json()["rows"][0]["original"],"SeaLake")
            self.call("POST",batch+"/cancel")
        doc = Document(BytesIO(self.export(10)))
        self.assertEqual(len(doc.inline_shapes),10)
        doc.paragraphs[1].text = doc.paragraphs[1].text.replace("Primary review batch ID","Review batch ID")
        self.upload(edited_document(doc),422)
        with ZipFile(BytesIO(self.export(101))) as archive:
            sizes = [len(cards(Document(BytesIO(archive.read(name))))) for name in archive.namelist() if name.endswith(".docx")]
        self.assertEqual(sizes,[100,1])

    def test_only_primary_routes_are_registered(self):
        paths = self.call("GET","/openapi.json").json()["paths"]
        self.assertFalse(any("/multilabel" in path for path in paths))
        self.assertIn("/api/predict/multi-patch",paths)
        self.assertIn("/api/predict/auto",paths)

    def seed_predictions(self):
        self.seed(9)
        version = "queue-test-checkpoint"
        previous = getattr(app.state,"studio_model_version",None)
        app.state.studio_model_version = version
        self.addCleanup(setattr,app.state,"studio_model_version",previous)
        samples = [
            ("SeaLake",.96,"Highway",.03,"A",version),
            ("SeaLake",.79,"River",.19,"A",version),
            ("SeaLake",.92,"Forest",.07,"B",version),
            ("Highway",.86,"SeaLake",.11,"A",version),
            ("Highway",.74,"Forest",.24,"C",version),
            ("Industrial",.47,"Highway",.40,"B",version),
            ("SeaLake",.99,"Forest",.01,"D","previous-checkpoint"),
            ("Forest",.98,"SeaLake",.01,"C",version),
        ]
        with self.store.connect(write=True) as db:
            for index,(label,prob,alternative,alternative_prob,group,checkpoint) in enumerate(samples):
                ranked = [{"class_name":label,"confidence":prob},{"class_name":alternative,"confidence":alternative_prob}]
                db.execute("UPDATE patches SET ai=?,metadata=json_set(metadata,'$.geo_group',?) WHERE patch_id=?",
                    (encode({"label":label,"confidence":prob,"calibrated_confidence":.99,"agreement":False,
                             "model_id":PHILIPPINE_MODEL_ID,"model_version":checkpoint,"top_three":ranked,"probabilities":ranked}),
                     group,f"fixture-{index:03}"))

    def queue(self, **filters):
        return self.call("GET","/api/studio/patches",params=filters).json()

    def test_review_queue_filters_counts_and_anchor(self):
        self.seed_predictions()
        def ids(**filters):
            return [p["patch_id"] for p in self.queue(**filters)["rows"]]

        self.assertEqual(ids(ai_classes="SeaLake",status="Pending",sort="confidence"),
                         ["fixture-000","fixture-002","fixture-001"])
        self.assertEqual(ids(ai_classes="Highway"),["fixture-003","fixture-004"])
        self.assertEqual(ids(ai_classes="Highway",ai_match="top3",sort="selected"),
                         ["fixture-003","fixture-004","fixture-005","fixture-000"])
        self.assertEqual(len(ids(ai_classes="SeaLake,Highway",ai_match="any")),5)
        self.assertEqual(ids(ai_band="very_low"),["fixture-005"])
        self.assertEqual(ids(ai_band="high"),["fixture-003"])
        self.assertEqual(ids(ai_classes="SeaLake",ai_band="custom",ai_min=.8,ai_max=.94),["fixture-002"])
        self.assertEqual(ids(ai_classes="SeaLake",geo_group="B"),["fixture-002"])
        self.assertEqual(ids(ai_classes="SeaLake",geo_group="  b "),["fixture-002"])
        with self.store.connect(write=True) as db:
            db.execute("UPDATE patches SET metadata=json_set(metadata,'$.geo_group','Grid 17.1, 121.9') WHERE patch_id='fixture-002'")
        for group in ("17.1,121.9", " grid 17.1,121.9 ", "Grid 17.1, 121.9"):
            self.assertEqual(ids(ai_classes="SeaLake",geo_group=group),["fixture-002"])
        filtered = self.queue(ai_classes="SeaLake",status="Pending",sort="confidence",size=1,page=2)
        self.assertEqual(filtered["rows"][0]["patch_id"],"fixture-002")
        self.online("fixture-002","River")
        anchored = self.queue(ai_classes="SeaLake",status="Pending",sort="confidence",size=1,page=2,anchor="fixture-001")
        self.assertEqual((anchored["count"],anchored["page"],anchored["rows"][0]["patch_id"]),(2,2,"fixture-001"))
        self.assertEqual(ids(ai_classes="SeaLake",status="Accepted",label="River",disagreement=True),["fixture-002"])
        stats = self.call("GET","/api/studio/review-availability").json()
        classes = {item["label"]:item for item in stats["classes"]}
        self.assertEqual((stats["missing"],stats["stale"]),(1,1))
        self.assertEqual((classes["SeaLake"]["candidates"],classes["SeaLake"]["pending"],classes["SeaLake"]["verified"]),(3,2,0))
        self.assertEqual((classes["River"]["verified"],classes["River"]["verified_groups"]),(1,1))

    def test_balanced_queue_geography_and_filtered_word_round_trip(self):
        self.seed_predictions()
        self.online("fixture-007","Forest")
        self.call("PUT","/api/studio/review-targets",json={"default":100,"overrides":{"SeaLake":200}})
        filters = {"queue_mode":"balance","sort":"confidence","status":"Pending"}
        ranking = self.queue(**filters)["rows"]
        self.assertEqual([row["ai"]["label"] for row in ranking[:3]],["SeaLake"]*3)
        self.assertEqual(len({row["review_group"] for row in ranking[:2]}),2)
        geo = self.queue(ai_classes="SeaLake,Highway",queue_mode="geography",sort="confidence")
        self.assertEqual(len({row["review_group"] for row in geo["rows"][:3]}),3)
        anchor = self.queue(**filters,size=1,anchor=ranking[1]["patch_id"])
        self.assertEqual((anchor["page"],anchor["rows"][0]["patch_id"]),(2,ranking[1]["patch_id"]))
        filters = {"ai_classes":"SeaLake","queue_mode":"geography","sort":"confidence","status":"Pending"}
        expected = [patch["patch_id"] for patch in self.queue(**filters)["rows"]]
        doc = Document(BytesIO(self.export(9,queue=filters)))
        identifiers = [cell.paragraphs[2].text.removeprefix("Patch ID: ") for cell in cards(doc)]
        self.assertEqual(identifiers,expected)
        self.assertFalse(any("Model reference" in p.text for cell in cards(doc) for p in cell.paragraphs))
        set_field(cards(doc)[0],"Primary classification","River")
        imported = self.upload(edited_document(doc))
        self.assertEqual(self.call("POST",imported+"/confirm",json={}).json()["imported"],1)
        self.assertEqual(self.patch(identifiers[0])["human_verified_label"],"River")
        self.assertNotIn(identifiers[0],[patch["patch_id"] for patch in self.queue(**filters)["rows"]])
