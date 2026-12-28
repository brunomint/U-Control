"""Área de dados locais da cópia da nuvem (droplet, UCONTROL_READONLY=1).

A cópia da nuvem (nuvem.ucontrolibrjoaoxxiii.com) é um espelho só-leitura
do Pi: o sync Pi->droplet substitui o banco `users.db` a cada poucos
minutos (ver readonly_guard.py). Para poder CRIAR dados direto na nuvem
que sobrevivam a esse sync, esses dados moram num 2º banco — o bind
`nuvem` = `instance/nuvem.db` — que o sync nunca toca.

Regras:
- É mão única: o Pi não enxerga esses dados (o sync só desce).
- São áreas NOVAS, sem equivalente no Pi (avisos/agenda/notas/links da
  nuvem), então não há união nem colisão com o que vem do Pi.
- `NUVEM_ID_BASE` fica reservado para quando (Fase 2) se quiser criar, na
  nuvem, linhas de tabelas que TAMBÉM vêm do Pi (músicas, ordens,
  usuários): ali os ids precisam começar acima dos do Pi pra não colidir
  na união. As áreas novas não precisam dele.
"""
import os

# 2º banco, nunca tocado pelo sync do Pi (resolve pra instance/nuvem.db).
NUVEM_BIND = 'nuvem'

# Piso de id pra linhas criadas na nuvem em tabelas compartilhadas com o
# Pi (Fase 2). Bem acima dos ids do Pi, pra nunca colidirem na união.
NUVEM_ID_BASE = 1_000_000

# Blueprints cuja escrita o readonly_guard libera mesmo no modo espelho —
# eles gravam só no banco da nuvem. Preenchido pelos próprios blueprints
# da área (registrar_blueprint), lido pelo guard.
BLUEPRINTS_NUVEM = set()


def modo_nuvem():
    """True quando esta instância é a cópia da nuvem (espelho só-leitura)."""
    return os.environ.get('UCONTROL_READONLY') == '1'


def registrar_blueprint(nome):
    """Marca um blueprint como da área da nuvem (escrita liberada no guard)."""
    BLUEPRINTS_NUVEM.add(nome)
