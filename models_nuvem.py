"""Modelos da área de dados locais da nuvem (bind `nuvem`, ver nuvem_local.py).

Cada modelo aqui tem `__bind_key__ = NUVEM_BIND`, então vive no 2º banco
(`instance/nuvem.db`), separado do `users.db` que o sync do Pi substitui.
Ficam de fora das migrations do Pi de propósito: o Alembic do projeto só
olha a metadata do bind padrão (migrations/env.py: `metadatas[None]`), e
`main.py` cria estas tabelas com `db.create_all(bind_key='nuvem')` no
start da cópia da nuvem.
"""
from extensions import db
from nuvem_local import NUVEM_BIND


class AvisoNuvem(db.Model):
    """Mural de avisos criado só na nuvem."""
    __bind_key__ = NUVEM_BIND
    __tablename__ = 'aviso_nuvem'
    id = db.Column(db.Integer, primary_key=True)
    texto = db.Column(db.String(500), nullable=False)
    criado_em = db.Column(db.DateTime, nullable=False, default=db.func.now())
