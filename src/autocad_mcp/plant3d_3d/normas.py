"""Color and layout rules used by the 3D builder.

Pipe colors: ABNT NBR 6493 (identification of industrial piping; NR-26 refers to it).
The color follows the FLUID, not the process role. Values are RGB approximations of the
Munsell references; check the project's painting spec when it has one (e.g. Petrobras N-1219).

Steel/access colors have no standard of their own; NBR 7195 (safety colors) gives yellow
for caution (railings, ladders, stairs). ``TUTORIAL`` keeps the course tutorial palette.
"""

NBR6493 = {
    "aluminio": (170, 175, 182),      # liquefied gases, flammables and low-viscosity fuels (solvents, light organics)
    "alaranjado": (255, 120, 0),      # non-gaseous chemicals (acids, etc.)
    "amarelo": (255, 210, 0),         # non-liquefied gases
    "azul": (0, 90, 210),             # compressed air
    "branco": (250, 250, 250),        # steam
    "cinza_claro": (215, 215, 215),   # vacuum
    "cinza_escuro": (80, 80, 80),     # electrical conduits
    "lilas": (170, 120, 200),         # alkalis
    "marrom": (120, 70, 30),          # fragmented materials (ores), crude oil
    "preto": (20, 20, 20),            # high-viscosity flammables/fuels (fuel oil, asphalt, tar)
    "verde": (0, 150, 70),            # water (except fire fighting)
    "vermelho": (220, 0, 0),          # fire-fighting water and substances
}

# service code -> NBR 6493 color name (codes used in P&ID line numbers)
SERVICO = {
    "P": "aluminio", "PRD": "aluminio", "RE": "aluminio", "REF": "aluminio", "VAP": "aluminio", "MP": "aluminio",
    "AC": "alaranjado", "CWS": "verde", "CWR": "verde", "BFW": "verde", "SC": "verde", "AG": "verde",
    "LS": "branco", "MS": "branco", "HS": "branco", "FO": "cinza_claro", "VAC": "cinza_claro",
    "PA": "azul", "IA": "azul", "N2": "amarelo", "FW": "vermelho",
}

NBR7195 = {"Railing": (255, 200, 0), "Stairs": (255, 200, 0), "Ladder": (255, 200, 0)}

TUTORIAL = {"Structural Members": (150, 155, 165), "Footing": (128, 128, 128), "Platform": (0, 255, 0),
            "Stairs": (255, 0, 255), "Ladder": (255, 0, 255), "Railing": (255, 200, 0)}


def cor_servico(servico: str) -> tuple:
    return NBR6493[SERVICO.get(servico, "aluminio")]


# Layout rules of thumb (sources in docs/plant3d-3d.md)
REGRAS = {
    "pipetrack_eixo_mm": 600,         # pipe axis on grade sleepers (bottom of pipe ~300-550 mm)
    "feixe_passo_mm": 300,            # pipe-to-pipe spacing in a bundle (230 if all < 10")
    "coluna_folga_casco_mm": (300, 900),  # risers clipped to the shell
    "vao_livre_passagem_mm": 2100,    # headroom over walkways
    "ilha_passo_max_mm": 3000,        # one platform every <= 3 m on a column
}
