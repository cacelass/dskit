"""
test_train_model.py — Tests para {{ project_slug }}/models/train_model.py
"""
import numpy as np
import pandas as pd
import pytest


{% if ml_type == "supervisado" %}
from {{ project_slug }}.models.train_model import (
    _build_models,
{% if model_type == "todos" or model_type == "KNN" %}
    _find_best_k,
{% endif %}
    train_models,
    load_models,
)


def _make_Xy():
    """Datos sintéticos pequeños para entrenamiento rápido en tests."""
{% if task_type == "clasificacion" %}
    from sklearn.datasets import make_classification
    X, y = make_classification(
        n_samples=120, n_features=4, n_classes=2, random_state=42
    )
{% else %}
    from sklearn.datasets import make_regression
    X, y = make_regression(
        n_samples=120, n_features=4, noise=0.1, random_state=42
    )
{% endif %}
    return X, y


@pytest.mark.smoke
def test_build_models_returns_dict():
    models = _build_models()
    assert isinstance(models, dict)
    assert len(models) > 0


def test_build_models_expected_keys():
    models = _build_models()
{% if task_type == "clasificacion" %}
{% if model_type == "todos" %}
    for key in ["KNN", "RandomForest", "LogisticRegression"]:
        assert key in models, f"Falta modelo: {key}"
{% else %}
    assert "{{ model_type }}" in models
{% endif %}
{% else %}
{% if model_type == "todos" %}
    for key in ["LinearRegression", "Ridge", "Lasso", "KNN", "RandomForest"]:
        assert key in models, f"Falta modelo: {key}"
{% else %}
    assert "{{ model_type }}" in models
{% endif %}
{% endif %}


{% if model_type == "todos" or model_type == "KNN" %}
def test_find_best_k_returns_int_in_range():
    X, y = _make_Xy()
    best_k = _find_best_k(X, y, k_range=range(1, 6))
    assert isinstance(best_k, int)
    assert 1 <= best_k <= 5

{% endif %}
def test_train_models_returns_trained_dict(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    assert isinstance(trained, dict)
    assert len(trained) > 0
    for model in trained.values():
        assert hasattr(model, "predict")


def test_train_models_saves_joblib_files(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    saved = list(patch_paths["MODELS_DIR"].glob("*.joblib"))
    assert len(saved) == len(trained)
    for name in trained:
        assert (patch_paths["MODELS_DIR"] / f"{name}.joblib").exists()


def test_load_models_loads_saved(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    loaded  = load_models()
    assert set(loaded.keys()) == set(trained.keys())
    for model in loaded.values():
        assert hasattr(model, "predict")


{% if model_type == "todos" or model_type == "RandomForest" %}
def test_load_models_specific_names(patch_paths):
    X, y = _make_Xy()
    train_models(X, y, tune_knn=False, cv_evaluate=False)
    loaded = load_models(["RandomForest"])
    assert "RandomForest" in loaded

{% endif %}
{% if model_type == "todos" or model_type == "SVM" %}
def test_svm_en_modelos_entrenados(patch_paths):
    """SVM debe estar en los modelos entrenados."""
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    assert "SVM" in trained
    assert hasattr(trained["SVM"], "predict")

{% endif %}
def test_load_models_missing_returns_empty(patch_paths):
    """Si no hay modelos guardados, load_models() debe devolver dict vacío."""
    loaded = load_models(["ModeloInexistente"])
    assert loaded == {}


def test_models_can_predict(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    for name, model in trained.items():
        preds = model.predict(X)
        assert len(preds) == len(y), f"{name}: longitud incorrecta"
{% if task_type == "clasificacion" %}
        assert set(preds).issubset({0, 1}), f"{name}: predicciones fuera de clases"
{% else %}
        assert np.issubdtype(preds.dtype, np.floating), f"{name}: se esperaban floats"
{% endif %}
{% endif %}


{% if ml_type == "no_supervisado" %}
from {{ project_slug }}.models.train_model import (
    _build_models,
    find_optimal_k,
    train_models,
    train_kmeans_pipeline,
    load_models,
)


def _make_X():
    from sklearn.datasets import make_blobs
    X, _ = make_blobs(n_samples=150, centers=3, n_features=4, random_state=42)
    return X


@pytest.mark.smoke
def test_build_models_returns_dict():
    models = _build_models(n_clusters=3)
    assert isinstance(models, dict)
    assert "KMeans" in models
    assert "AgglomerativeClustering" in models


def test_find_optimal_k_returns_expected_keys():
    X = _make_X()
    result = find_optimal_k(X, k_range=range(2, 5))
    for key in ["k_range", "inertias", "silhouettes", "db_scores", "ch_scores"]:
        assert key in result, f"Falta clave: {key}"


def test_find_optimal_k_lengths_match():
    X = _make_X()
    result = find_optimal_k(X, k_range=range(2, 5))
    n = len(result["k_range"])
    for key in ["inertias", "silhouettes", "db_scores", "ch_scores"]:
        assert len(result[key]) == n, f"{key}: longitud incorrecta"


def test_find_optimal_k_silhouette_range():
    """Silhouette score debe estar en [-1, 1]."""
    X = _make_X()
    result = find_optimal_k(X, k_range=range(2, 4))
    for s in result["silhouettes"]:
        assert -1.0 <= s <= 1.0


def test_train_models_fits_and_saves(patch_paths):
    X = _make_X()
    fitted = train_models(X, n_clusters=3)
    assert len(fitted) > 0
    for name in fitted:
        assert (patch_paths["MODELS_DIR"] / f"{name}.joblib").exists()


def test_train_models_asignan_cluster_a_cada_muestra(patch_paths):
    """
    Todo modelo ajustado debe poder asignar un cluster a cada muestra.

    El contrato NO es `labels_`: `GaussianMixture` no lo tiene y no lo necesita,
    porque expone `.predict()`. El codigo de produccion ya lo resuelve asi
    (`model.labels_ if hasattr(...) else model.predict(X)`), asi que exigir
    `labels_` a todos era un test mas estricto que la implementacion — y llevaba
    la suite en rojo desde que se anadio GaussianMixture.
    """
    X = _make_X()
    fitted = train_models(X, n_clusters=3)
    for name, model in fitted.items():
        etiquetas = getattr(model, "labels_", None)
        if etiquetas is None:
            assert hasattr(model, "predict"), f"{name} no expone labels_ ni predict"
            etiquetas = model.predict(X)
        assert len(etiquetas) == len(X), f"{name} no etiqueta todas las muestras"


{% if cluster_model == "todos" or cluster_model == "KMeans" %}
def test_train_kmeans_pipeline(patch_paths):
    from sklearn.datasets import make_classification
    X, y = make_classification(
        n_samples=120, n_features=4, n_classes=2, random_state=42
    )
    pipeline = train_kmeans_pipeline(X, y, n_clusters=5)
    assert hasattr(pipeline, "predict")
    assert (patch_paths["MODELS_DIR"] / "KMeansPipeline.joblib").exists()

{% endif %}
def test_load_models_after_train(patch_paths):
    X = _make_X()
    fitted  = train_models(X, n_clusters=3)
    loaded  = load_models()
    assert set(loaded.keys()) == set(fitted.keys())
{% endif %}


{% if ml_type == "redes_neuronales" %}
torch = pytest.importorskip("torch")
from {{ project_slug }}.models.train_model import (
    MLP, CNN1D, LSTMClassifier, GRUClassifier, TransformerClassifier,
    _build_model, train_models, load_model, MODEL_NAME,
)

INPUT_DIM  = 8
OUTPUT_DIM = 3
BATCH      = 10


# ─── Forward pass por arquitectura ─────────────────────────────────────────

@pytest.mark.smoke
def test_mlp_forward():
    model = MLP(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM, hidden_dims=[16, 8])
    out   = model(torch.randn(BATCH, INPUT_DIM))
    assert out.shape == (BATCH, OUTPUT_DIM)


def test_cnn1d_forward():
    model = CNN1D(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    out   = model(torch.randn(BATCH, INPUT_DIM))
    assert out.shape == (BATCH, OUTPUT_DIM)


def test_lstm_forward():
    model = LSTMClassifier(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    out   = model(torch.randn(BATCH, INPUT_DIM))
    assert out.shape == (BATCH, OUTPUT_DIM)


def test_gru_forward():
    model = GRUClassifier(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    out   = model(torch.randn(BATCH, INPUT_DIM))
    assert out.shape == (BATCH, OUTPUT_DIM)


def test_transformer_forward():
    model = TransformerClassifier(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    out   = model(torch.randn(BATCH, INPUT_DIM))
    assert out.shape == (BATCH, OUTPUT_DIM)


def test_build_model_returns_correct_architecture():
    model = _build_model(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    assert hasattr(model, "forward")
    out = model(torch.randn(BATCH, INPUT_DIM))
    assert out.shape == (BATCH, OUTPUT_DIM)


def test_lstm_get_embeddings():
    model = LSTMClassifier(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    X = torch.randn(BATCH, 5, INPUT_DIM)
    emb = model.get_embeddings(X)
    assert emb.shape == (BATCH, 64)  # hidden_dim=64 por defecto


def test_gru_get_embeddings():
    model = GRUClassifier(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    X = torch.randn(BATCH, 5, INPUT_DIM)
    emb = model.get_embeddings(X)
    assert emb.shape == (BATCH, 64)  # hidden_dim=64 por defecto


def test_transformer_get_embeddings():
    model = TransformerClassifier(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    X = torch.randn(BATCH, 5, INPUT_DIM)
    emb = model.get_embeddings(X)
    assert emb.shape == (BATCH, 5, 64)  # (batch, seq_len, d_model=64)


def test_transformer_get_attention_weights():
    model = TransformerClassifier(input_dim=INPUT_DIM, output_dim=OUTPUT_DIM)
    X = torch.randn(BATCH, 5, INPUT_DIM)
    att = model.get_attention_weights(X)
    assert att is not None
    assert att.dim() == 4  # (batch, heads, seq_len, seq_len)


def _make_nn_splits():
    import pandas as pd
    from sklearn.model_selection import train_test_split
    np.random.seed(42)
    X = pd.DataFrame(np.random.randn(80, INPUT_DIM),
                     columns=[f"f{i}" for i in range(INPUT_DIM)])
    y = pd.Series((X["f0"] + X["f1"] > 0).astype(int), name="target")
    return train_test_split(X, y, test_size=0.2, random_state=42)


def test_train_models_returns_dict(patch_paths):
    X_train, _, y_train, _ = _make_nn_splits()
    trained = train_models(
        X_train, y_train,
        input_dim=X_train.shape[1],
        output_dim=int(y_train.nunique()),
        epochs=2, batch_size=16, checkpoint_every=0,
    )
    assert isinstance(trained, dict)
    assert MODEL_NAME in trained


def test_train_models_saves_pt(patch_paths):
    X_train, _, y_train, _ = _make_nn_splits()
    train_models(
        X_train, y_train,
        input_dim=X_train.shape[1],
        output_dim=int(y_train.nunique()),
        epochs=2, batch_size=16, checkpoint_every=0,
    )
    assert (patch_paths["MODELS_DIR"] / f"{MODEL_NAME}_final.pt").exists()


def test_load_model_after_train(patch_paths):
    X_train, _, y_train, _ = _make_nn_splits()
    train_models(
        X_train, y_train,
        input_dim=X_train.shape[1],
        output_dim=int(y_train.nunique()),
        epochs=2, batch_size=16, checkpoint_every=0,
    )
    model = load_model(
        input_dim=X_train.shape[1],
        output_dim=int(y_train.nunique()),
    )
    assert hasattr(model, "forward")
{% endif %}


{% if ml_type == "hibrido" %}
from {{ project_slug }}.models.train_model import (
    _build_models,
{% if model_type == "todos" or model_type == "KNN" %}
    _find_best_k,
{% endif %}
    train_models,
    load_models,
)


def _make_Xy():
    """Datos sintéticos pequeños para entrenamiento rápido en tests."""
{% if task_type == "clasificacion" %}
    from sklearn.datasets import make_classification
    X, y = make_classification(
        n_samples=120, n_features=4, n_classes=2, random_state=42
    )
{% else %}
    from sklearn.datasets import make_regression
    X, y = make_regression(
        n_samples=120, n_features=4, noise=0.1, random_state=42
    )
{% endif %}
    return X, y


@pytest.mark.smoke
def test_build_models_returns_dict():
    models = _build_models(strategy="pca_clf")
    assert isinstance(models, dict)
    assert len(models) > 0


def test_train_models_returns_trained_dict(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    assert isinstance(trained, dict)
    assert len(trained) > 0
    for model in trained.values():
        assert hasattr(model, "predict")


def test_train_models_saves_joblib_files(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    for name in trained:
        assert (patch_paths["MODELS_DIR"] / f"{name}.joblib").exists()


def test_load_models_loads_saved(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    loaded  = load_models()
    assert set(loaded.keys()) == set(trained.keys())


def test_models_can_predict(patch_paths):
    X, y = _make_Xy()
    trained = train_models(X, y, tune_knn=False, cv_evaluate=False)
    for name, model in trained.items():
        preds = model.predict(X)
        assert len(preds) == len(y), f"{name}: longitud incorrecta"
{% if task_type == "clasificacion" %}
        assert set(preds).issubset({0, 1}), f"{name}: predicciones fuera de clases"
{% else %}
        assert np.issubdtype(preds.dtype, np.floating), f"{name}: se esperaban floats"
{% endif %}
{% endif %}


{% if ml_type == "series_temporales" %}
from {{ project_slug }}.models.train_model import (
    train_models,
    load_models,
)


def _make_series(n=60):
    """Serie sintética con tendencia y estacionalidad."""
    t = np.arange(n)
    return 10 + 0.1 * t + 2 * np.sin(2 * np.pi * t / 12) + np.random.randn(n) * 0.2


def test_train_models_returns_dict(patch_paths):
    models = train_models(_make_series(), seasonal_period=12, selected="Naive")
    assert isinstance(models, dict)
    assert set(models) == {"Naive"}


def test_train_models_saves_joblib_files(patch_paths):
    models = train_models(_make_series(), seasonal_period=12, selected="Naive")
    for name in models:
        assert (patch_paths["MODELS_DIR"] / f"{name}.joblib").exists()


def test_forecast_length_matches_request(patch_paths):
    models = train_models(_make_series(), seasonal_period=12, selected="Naive")
    forecast = models["Naive"].forecast(7)
    assert len(forecast) == 7
    assert np.all(np.isfinite(forecast))


def test_seasonal_naive_repeats_last_cycle(patch_paths):
    from {{ project_slug }}.models.train_model import _SeasonalNaiveForecaster
    y = _make_series(36)
    model = _SeasonalNaiveForecaster(period=12).fit(y)
    forecast = model.forecast(12)
    assert np.allclose(forecast, y[-12:])


def test_load_models_after_train(patch_paths):
    trained = train_models(_make_series(), seasonal_period=12, selected="Naive")
    loaded = load_models()
    assert set(loaded.keys()) == set(trained.keys())
{% endif %}
