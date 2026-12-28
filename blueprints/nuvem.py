"""Área "Nuvem": páginas que SÓ existem na cópia da nuvem (droplet).

Os dados criados aqui vivem no 2º banco (`instance/nuvem.db`, bind
`nuvem`) e o sync Pi->droplet nunca os toca — então sobrevivem a cada
sincronização. O Pi não os enxerga (o sync é mão única, só desce).

Este blueprint é registrado só no modo espelho (main.py, quando
`UCONTROL_READONLY=1`) e suas escritas são liberadas no readonly_guard
via `nuvem_local.registrar_blueprint('nuvem')`. Fora da nuvem (Pi, dev)
as rotas nem existem.
"""
from datetime import datetime

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from werkzeug.security import generate_password_hash

import nuvem_local
from extensions import db
from i18n import gettext as _
from models import User
from models_nuvem import AvisoNuvem, EventoNuvem, LinkNuvem, NotaNuvem, UserNuvem

nuvem_bp = Blueprint('nuvem', __name__, url_prefix='/nuvem')
nuvem_local.registrar_blueprint('nuvem')


# ── Avisos ───────────────────────────────────────────────────────────────

@nuvem_bp.route('/avisos')
@login_required
def avisos():
    itens = AvisoNuvem.query.order_by(AvisoNuvem.criado_em.desc()).all()
    return render_template('nuvem_avisos.html', itens=itens)


@nuvem_bp.post('/avisos')
@login_required
def avisos_criar():
    texto = (request.form.get('texto') or '').strip()
    if texto:
        db.session.add(AvisoNuvem(texto=texto[:500]))
        db.session.commit()
    return redirect(url_for('nuvem.avisos'))


@nuvem_bp.post('/avisos/<int:aviso_id>/apagar')
@login_required
def avisos_apagar(aviso_id):
    aviso = db.session.get(AvisoNuvem, aviso_id)
    if aviso:
        db.session.delete(aviso)
        db.session.commit()
    return redirect(url_for('nuvem.avisos'))


# ── Agenda / eventos ─────────────────────────────────────────────────────

@nuvem_bp.route('/agenda')
@login_required
def agenda():
    itens = EventoNuvem.query.order_by(
        EventoNuvem.quando.is_(None), EventoNuvem.quando.asc(),
        EventoNuvem.criado_em.desc()).all()
    return render_template('nuvem_agenda.html', itens=itens)


@nuvem_bp.post('/agenda')
@login_required
def agenda_criar():
    titulo = (request.form.get('titulo') or '').strip()
    descricao = (request.form.get('descricao') or '').strip()
    quando = None
    data_txt = (request.form.get('quando') or '').strip()
    if data_txt:
        try:
            quando = datetime.strptime(data_txt, '%Y-%m-%d').date()
        except ValueError:
            quando = None
    if titulo:
        db.session.add(EventoNuvem(
            titulo=titulo[:300], quando=quando, descricao=descricao[:1000] or None))
        db.session.commit()
    return redirect(url_for('nuvem.agenda'))


@nuvem_bp.post('/agenda/<int:evento_id>/apagar')
@login_required
def agenda_apagar(evento_id):
    evento = db.session.get(EventoNuvem, evento_id)
    if evento:
        db.session.delete(evento)
        db.session.commit()
    return redirect(url_for('nuvem.agenda'))


# ── Anotações / notas ────────────────────────────────────────────────────

@nuvem_bp.route('/notas')
@login_required
def notas():
    itens = NotaNuvem.query.order_by(NotaNuvem.criado_em.desc()).all()
    return render_template('nuvem_notas.html', itens=itens)


@nuvem_bp.post('/notas')
@login_required
def notas_criar():
    titulo = (request.form.get('titulo') or '').strip()
    texto = (request.form.get('texto') or '').strip()
    if texto:
        db.session.add(NotaNuvem(titulo=titulo[:300] or None, texto=texto))
        db.session.commit()
    return redirect(url_for('nuvem.notas'))


@nuvem_bp.post('/notas/<int:nota_id>/apagar')
@login_required
def notas_apagar(nota_id):
    nota = db.session.get(NotaNuvem, nota_id)
    if nota:
        db.session.delete(nota)
        db.session.commit()
    return redirect(url_for('nuvem.notas'))


# ── Links úteis ──────────────────────────────────────────────────────────

@nuvem_bp.route('/links')
@login_required
def links():
    itens = LinkNuvem.query.order_by(LinkNuvem.criado_em.desc()).all()
    return render_template('nuvem_links.html', itens=itens)


@nuvem_bp.post('/links')
@login_required
def links_criar():
    nome = (request.form.get('nome') or '').strip()
    url = (request.form.get('url') or '').strip()
    if url and not url.startswith(('http://', 'https://')):
        url = 'https://' + url
    if nome and url:
        db.session.add(LinkNuvem(nome=nome[:200], url=url[:1000]))
        db.session.commit()
    return redirect(url_for('nuvem.links'))


@nuvem_bp.post('/links/<int:link_id>/apagar')
@login_required
def links_apagar(link_id):
    link = db.session.get(LinkNuvem, link_id)
    if link:
        db.session.delete(link)
        db.session.commit()
    return redirect(url_for('nuvem.links'))


# ── Usuários da nuvem ────────────────────────────────────────────────────

@nuvem_bp.route('/usuarios')
@login_required
def usuarios():
    nuvem = UserNuvem.query.order_by(UserNuvem.username).all()
    # Usuários vindos do Pi aparecem só como referência (só-leitura aqui).
    pi = User.query.order_by(User.username).all()
    return render_template('nuvem_usuarios.html', usuarios_nuvem=nuvem, usuarios_pi=pi)


@nuvem_bp.post('/usuarios')
@login_required
def usuarios_criar():
    username = (request.form.get('username') or '').strip()
    password = request.form.get('password') or ''
    if not username or not password:
        flash(_('Preencha usuário e senha.'), 'error')
    elif (User.query.filter_by(username=username).first()
          or UserNuvem.query.filter_by(username=username).first()):
        # Nome repetido (no Pi ou na nuvem) tornaria o login ambíguo.
        flash(_('Já existe um usuário com esse nome.'), 'error')
    else:
        # id a partir de NUVEM_ID_BASE, acima dos ids do Pi (ver auth.py).
        maior = db.session.query(func.max(UserNuvem.id)).scalar() or 0
        novo_id = max(maior, nuvem_local.NUVEM_ID_BASE - 1) + 1
        db.session.add(UserNuvem(
            id=novo_id, username=username,
            password=generate_password_hash(password, method='pbkdf2:sha256')))
        db.session.commit()
        flash(_('Usuário da nuvem criado.'))
    return redirect(url_for('nuvem.usuarios'))


@nuvem_bp.post('/usuarios/<int:user_id>/apagar')
@login_required
def usuarios_apagar(user_id):
    usuario = db.session.get(UserNuvem, user_id)
    if usuario and usuario.id == current_user.id:
        flash(_('Você não pode remover o próprio usuário.'), 'error')
    elif usuario:
        db.session.delete(usuario)
        db.session.commit()
        flash(_('Usuário removido com sucesso.'))
    else:
        flash(_('Usuário não encontrado.'), 'error')
    return redirect(url_for('nuvem.usuarios'))
