# core/indexer.py

import numpy as np
from core.embeddings import deserialize_vec, cosine_distance
from core.database import conn_registry

# Attempts to load FAISS for optimized high-dimensional vector similarity search.
try:
    import faiss
    HAS_FAISS = True
except Exception:
    HAS_FAISS = False

class FaceIndex:
    """
    Maintains an in-memory index of facial embeddings for rapid matching.
    Utilizes FAISS when available, otherwise defaults to a numpy dot-product fallback.
    """
    def __init__(self):
        self.labels = []
        self.mat = None
        self.faiss_index = None

    def rebuild(self):
        """Fetches active encodings from the database and rebuilds the search index."""
        vecs, labels = [], []
        
        with conn_registry() as c:
            for label, emb in c.execute("SELECT label, embedding FROM faces_registry WHERE deleted_at IS NULL"):
                labels.append(label)
                vecs.append(deserialize_vec(emb))
                
        if not vecs:
            self.labels, self.mat, self.faiss_index = [], None, None
            return
            
        self.labels = labels
        self.mat = np.vstack(vecs).astype("float32")
        
        if HAS_FAISS:
            dim = self.mat.shape[1]
            self.faiss_index = faiss.IndexFlatIP(dim)
            # Normalize vectors to ensure Inner Product equates to Cosine Similarity
            X = self.mat / (np.linalg.norm(self.mat, axis=1, keepdims=True) + 1e-8)
            self.faiss_index.add(X)

    def search(self, vec, topk=1):
        """Queries the index for the closest match to the provided embedding vector."""
        if self.mat is None or not len(self.labels): 
            return "", 1e9
            
        v = vec / (np.linalg.norm(vec)+1e-8)
        
        if HAS_FAISS and self.faiss_index is not None:
            D, I = self.faiss_index.search(v.reshape(1,-1), topk)
            idx = I[0][0]
            cos = float(D[0][0])
            return self.labels[idx], 1.0 - cos
            
        # Standard numpy fallback if FAISS fails to load
        best, best_i = 9e9, -1
        for i, row in enumerate(self.mat):
            d = 1.0 - float(np.dot(row, vec) / (np.linalg.norm(row)*np.linalg.norm(vec) + 1e-8))
            if d < best: 
                best, best_i = d, i
        return self.labels[best_i], best

INDEX = FaceIndex()