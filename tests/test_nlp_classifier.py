"""Unit tests for NLP Classifier module (KAN-16)."""
from src.nlp.classifier import train_and_compare_models


class TestBenchmarkExecution:
    def test_benchmark_returns_metrics(self, tmp_path):
        """Verify train_and_compare_models computes all required metrics."""
        test_out_path = tmp_path / "test_classifier.joblib"
        results = train_and_compare_models(output_classifier_path=test_out_path)
        assert "benchmark" in results
        assert "best_model_name" in results
        assert test_out_path.exists()

        benchmarks = results["benchmark"]
        for model_name, metrics in benchmarks.items():
            assert "cv_accuracy_mean" in metrics
            assert "cv_macro_f1_mean" in metrics
            assert "test_accuracy" in metrics
            assert "test_macro_f1" in metrics
            assert metrics["cv_macro_f1_mean"] > 0.85
            assert metrics["test_macro_f1"] > 0.80
