"""Unit tests for Vietnamese NLP Text Preprocessor (KAN-14 / FR-09)."""
import unicodedata

from src.nlp.preprocessor import preprocess


class TestFullPreprocessingPipeline:
    def test_end_to_end_pipeline(self):
        raw = "GD ma TRX260148291038: Thanh toan tien dien EVN thang 05/2026 tai STK 091238491823!"
        res = preprocess(raw)
        # Should be lowercase
        assert res == res.lower()
        # Should NOT contain code, STK, punctuation
        assert "trx" not in res
        assert "091238491823" not in res
        assert "!" not in res
        assert ":" not in res
        # Should contain key semantic terms
        assert "thanh_toán" in res or "thanh toan" in res
        assert "tiền_điện" in res or "tien dien" in res
        assert "evn" in res

        # Also verify NFD -> NFC normalization inside the full pipeline
        nfd_raw = unicodedata.normalize("NFD", "tiền ăn sáng phở bò")
        nfc_res = preprocess(nfd_raw)
        assert unicodedata.is_normalized("NFC", nfc_res)
        assert "ăn" in nfc_res

    def test_edge_cases(self):
        assert preprocess("") == ""
        assert preprocess(None) == ""
        assert preprocess("   ") == ""
        assert preprocess("123456789") == ""
        assert preprocess("!!!@@@###$$$") == ""
