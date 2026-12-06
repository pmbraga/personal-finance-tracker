"""
features.py - text representations that need code of their own to be saved inside a model.

A saved model is a scikit-learn Pipeline (text in, category out) written with joblib. joblib
stores a class by its import path, so anything used in a pipeline must be importable the same
way when it is trained (ml_categoriser.py) and when it is used (categorise.py): as ml.features.
"""
from sklearn.base import BaseEstimator, TransformerMixin

_models = {}     # model name -> loaded SentenceTransformer, shared by every pipeline in the process
_vectors = {}    # (model name, text) -> embedding, so trying several classifiers encodes each text once


class SentenceEmbedder(BaseEstimator, TransformerMixin):
    """Turns descriptions into sentence-transformer embeddings (dense vectors).

    Only the model's name is saved with the pipeline, not its weights: they are loaded (and
    downloaded the first time) from the sentence-transformers cache when first needed.
    """

    def __init__(self, model_name="all-MiniLM-L6-v2", batch_size=32):
        self.model_name = model_name
        self.batch_size = batch_size

    def fit(self, X, y=None):
        return self

    def transform(self, X):
        import numpy as np
        texts = list(X)
        missing = list(dict.fromkeys(t for t in texts if (self.model_name, t) not in _vectors))
        if missing:
            if self.model_name not in _models:
                from sentence_transformers import SentenceTransformer
                _models[self.model_name] = SentenceTransformer(self.model_name)
            encoded = _models[self.model_name].encode(missing, batch_size=self.batch_size,
                                                      show_progress_bar=False)
            _vectors.update(((self.model_name, t), v) for t, v in zip(missing, encoded))
        return np.array([_vectors[(self.model_name, t)] for t in texts])
