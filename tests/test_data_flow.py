import os
import unittest
from copy import deepcopy
from types import SimpleNamespace

os.environ["SECRET_KEY"] = "test-secret"
os.environ["MONGO_URI"] = "mongodb://localhost:27017"

import Main


class FakeCollection:
    def __init__(self):
        self.documents = []

    def create_index(self, *args, **kwargs):
        return None

    def find(self, query):
        return [
            deepcopy(document)
            for document in self.documents
            if all(document.get(key) == value for key, value in query.items())
        ]

    def find_one(self, query):
        return next(iter(self.find(query)), None)

    def insert_one(self, document):
        inserted = deepcopy(document)
        inserted["_id"] = Main.ObjectId()
        self.documents.append(inserted)
        return SimpleNamespace(inserted_id=inserted["_id"])

    def update_one(self, query, update, upsert=False):
        document = next(
            (
                existing
                for existing in self.documents
                if all(existing.get(key) == value for key, value in query.items())
            ),
            None,
        )
        if document is None:
            if not upsert:
                return SimpleNamespace(upserted_id=None)
            document = deepcopy(query)
            document.update(deepcopy(update.get("$setOnInsert", {})))
            self.documents.append(document)
            return SimpleNamespace(upserted_id=document.get("_id"))

        document.update(deepcopy(update.get("$set", {})))
        return SimpleNamespace(upserted_id=None)

    def delete_one(self, query):
        self.documents = [
            document for document in self.documents
            if not all(document.get(key) == value for key, value in query.items())
        ]


class FlaskDataFlowTests(unittest.TestCase):
    def setUp(self):
        self.users = FakeCollection()
        self.strains = FakeCollection()
        Main.user_collection = self.users
        Main.strain_collection = self.strains
        Main.ensure_user_indexes.cache_clear()
        Main.load_strain_catalog.cache_clear()
        Main.app.config["TESTING"] = True
        self.client = Main.app.test_client()

    def test_registration_likes_and_profile_use_mongo_collections(self):
        strain = {
            "_id": "Blue Dream",
            "id": "Blue Dream",
            "name": "Blue Dream",
            "subspecies": "Hybrid",
            "scores": {feeling: 8 for feeling in Main.FEELING_ORDER},
        }
        self.strains.documents.append(strain)

        response = self.client.post(
            "/register",
            data={
                "name": "Test User",
                "email": "test@example.com",
                "password": "test-password",
                "desired_feeling": "relaxed",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertIsNotNone(self.users.find_one({"email": "test@example.com"}))

        home = self.client.get("/home")
        self.assertEqual(home.status_code, 200)
        self.assertIn(b"Blue Dream", home.data)

        like_response = self.client.post(
            "/likes/Blue%20Dream",
            headers={"Accept": "application/json"},
        )
        self.assertEqual(like_response.json, {"liked": True})
        self.assertEqual(
            self.users.find_one({"email": "test@example.com"})["profile"][
                "liked_strains"
            ],
            ["Blue Dream"],
        )

        profile = self.client.get("/profile")
        self.assertEqual(profile.status_code, 200)
        self.assertIn(b"Blue Dream", profile.data)

    def test_seed_strains_cli_populates_collection_without_legacy_sql(self):
        result = Main.app.test_cli_runner().invoke(
            args=["seed-strains"],
        )

        self.assertEqual(result.exit_code, 0, result.output)
        self.assertGreater(len(self.strains.documents), 0)
        self.assertIn("Imported", result.output)
        seeded_documents = deepcopy(self.strains.documents)

        rerun = Main.app.test_cli_runner().invoke(args=["seed-strains"])

        self.assertEqual(rerun.exit_code, 0, rerun.output)
        self.assertEqual(self.strains.documents, seeded_documents)


if __name__ == "__main__":
    unittest.main()
