"""Área "Nuvem": páginas que SÓ existem na cópia da nuvem (droplet).

Os dados criados aqui vivem no 2º banco (`instance/nuvem.db`, bind
`nuvem`) e o sync Pi->droplet nunca os toca — então sobrevivem a cada
sincronização. O Pi não os enxerga (o sync é mão única, só desce).

Este blueprint é registrado só no modo espelho (main.py, quando
`UCONTROL_READONLY=1`) e suas escritas são liberadas no readonly_guard
via `nuvem_local.registrar_blueprint('nuvem')`. Fora da nuvem (Pi, dev)
as rotas nem existem.
"""
from flask import Blueprint, redirect, render_template, request, url_for
from flask_login import login_required

import nuvem_local
from extensions import db
from models_nuvem import AvisoNuvem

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
