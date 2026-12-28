"""Modelos da área de dados locais da nuvem (bind `nuvem`, ver nuvem_local.py).

Cada modelo aqui tem `__bind_key__ = NUVEM_BIND`, então vive no 2º banco
(`instance/nuvem.db`), separado do `users.db` que o sync do Pi substitui.
Ficam de fora das migrations do Pi de propósito: o Alembic do projeto só
olha a metadata do bind padrão (migrations/env.py: `metadatas[None]`), e
`main.py` cria estas tabelas com `db.create_all(bind_key='nuvem')` no
start da cópia da nuvem.
"""
from flask_login import UserMixin

from extensions import db
from nuvem_local import NUVEM_BIND


class AvisoNuvem(db.Model):
    """Mural de avisos criado só na nuvem."""
    __bind_key__ = NUVEM_BIND
    __tablename__ = 'aviso_nuvem'
    id = db.Column(db.Integer, primary_key=True)
    texto = db.Column(db.String(500), nullable=False)
    criado_em = db.Column(db.DateTime, nullable=False, default=db.func.now())


class EventoNuvem(db.Model):
    """Agenda/eventos criados só na nuvem."""
    __bind_key__ = NUVEM_BIND
    __tablename__ = 'evento_nuvem'
    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(300), nullable=False)
    quando = db.Column(db.Date, nullable=True)
    descricao = db.Column(db.String(1000), nullable=True)
    criado_em = db.Column(db.DateTime, nullable=False, default=db.func.now())


class NotaNuvem(db.Model):
    """Anotações livres guardadas só na nuvem."""
    __bind_key__ = NUVEM_BIND
    __tablename__ = 'nota_nuvem'
    id = db.Column(db.Integer, primary_key=True)
    titulo = db.Column(db.String(300), nullable=True)
    texto = db.Column(db.Text, nullable=False)
    criado_em = db.Column(db.DateTime, nullable=False, default=db.func.now())


class LinkNuvem(db.Model):
    """Links úteis guardados só na nuvem."""
    __bind_key__ = NUVEM_BIND
    __tablename__ = 'link_nuvem'
    id = db.Column(db.Integer, primary_key=True)
    nome = db.Column(db.String(200), nullable=False)
    url = db.Column(db.String(1000), nullable=False)
    criado_em = db.Column(db.DateTime, nullable=False, default=db.func.now())


class UserNuvem(UserMixin, db.Model):
    """Usuário que existe só na cópia da nuvem (login no droplet, sem conta
    no Pi). O id é atribuído a partir de NUVEM_ID_BASE (ver nuvem_local.py)
    pra nunca colidir com os ids dos usuários vindos do Pi — o user_loader
    (blueprints/auth.py) decide de qual banco carregar pela faixa do id."""
    __bind_key__ = NUVEM_BIND
    __tablename__ = 'user_nuvem'
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(150), unique=True, nullable=False)
    password = db.Column(db.String(255), nullable=False)
    criado_em = db.Column(db.DateTime, nullable=False, default=db.func.now())
