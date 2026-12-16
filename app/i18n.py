"""English/Spanish localisation for reports and verdicts."""

from __future__ import annotations

from typing import Any

SUPPORTED_LOCALES = ("en", "es")

LABELS: dict[str, dict[str, str]] = {
    "es": {
        "report_title": "# Informe de Mutante",
        "executive_summary": "## Resumen ejecutivo",
        "comparison": "## Comparación con la ejecución anterior",
        "previous_job": "Ejecución anterior",
        "current_score": "Puntuación actual",
        "fixed_survivors": "Mutantes supervivientes corregidos",
        "new_survivors": "Nuevos mutantes supervivientes",
        "new_survivor": "Nuevo superviviente",
        "repository": "Repositorio",
        "runner": "Ejecutor",
        "baseline": "Línea base",
        "passed": "superada",
        "failed": "fallida",
        "sandbox": "Sandbox",
        "mutation_score": "Puntuación de mutación",
        "outcomes": "Resultados",
        "verdict": "Veredicto",
        "score_rule": "Puntuación = eliminados / (total - errores); los tiempos agotados son válidos pero no eliminados.",
        "incremental": "Incremental",
        "coverage": "Guiado por cobertura",
        "warning": "Aviso",
        "score_by_operator": "## Puntuación por operador",
        "operator": "Operador",
        "generated": "Generados",
        "killed": "Eliminados",
        "survived": "Supervivientes",
        "score": "Puntuación",
        "no_operator_stats": "No hay estadísticas de operadores.",
        "surviving_mutants": "## Mutantes supervivientes",
        "no_survivors": "No hay mutantes supervivientes: todas las mutaciones fueron detectadas.",
        "killed_mutants": "## Mutantes eliminados",
        "timeout_mutants": "## Mutantes con tiempo agotado",
        "error_mutants": "## Mutantes con error",
        "suggested_test": "Prueba sugerida",
        "verified": "verificada",
        "verification": "Verificación",
        "possible_equivalent": "Posible mutante equivalente",
        "network": "red",
        "points": "puntos",
        "verdict_strong": "Suite sólida: la mayoría de los errores inyectados fueron detectados.",
        "verdict_needs": "Necesita atención: varios errores inyectados pasaron desapercibidos.",
        "verdict_weak": "Suite débil: tus pruebas no detectan muchos errores realistas.",
    }
}

EXPLANATIONS_ES: dict[str, str] = {
    "compare": (
        "Todas las pruebas siguen pasando cuando `{before}` se convierte en `{after}` "
        "en {where}. Ninguna prueba comprueba {hint}, así que este error de límite "
        "pasaría desapercibido."
    ),
    "boolop": (
        "Todas las pruebas siguen pasando cuando `{before}` se convierte en `{after}` "
        "en {where}. Ninguna prueba cubre un caso en el que las dos condiciones discrepen."
    ),
    "binop": (
        "Todas las pruebas siguen pasando cuando `{before}` cambia a `{after}` en {where}. "
        "El resultado aritmético de esta ruta nunca se comprueba."
    ),
    "augassign": (
        "Todas las pruebas siguen pasando cuando `{before}` se convierte en `{after}` "
        "en {where}. El valor acumulado nunca se comprueba en esta ruta."
    ),
    "ifexp": (
        "Todas las pruebas siguen pasando cuando se intercambian las ramas de la "
        "expresión condicional en {where}. Ninguna prueba distingue la rama verdadera "
        "de la falsa."
    ),
    "string": (
        "Todas las pruebas siguen pasando cuando la cadena `{before}` se convierte en "
        "`{after}` en {where}. Ninguna aserción ni rama depende de este texto."
    ),
    "constant": (
        "Todas las pruebas siguen pasando cuando `{before}` se sustituye por `{after}` "
        "en {where}. Las aserciones no dependen de este valor o falta el caso que los distingue."
    ),
    "not": (
        "Todas las pruebas siguen pasando cuando se elimina la negación (`{before}` -> "
        "`{after}`) en {where}. La rama falsa nunca se comprueba."
    ),
    "return": (
        "Todas las pruebas siguen pasando cuando `{before}` se sustituye por `{after}` "
        "en {where}. Quien llama no comprueba el valor devuelto en esta ruta."
    ),
    "condition": (
        "Todas las pruebas siguen pasando cuando la condición se niega (`{before}` -> "
        "`{after}`) en {where}. Hacen falta aserciones en ambas ramas."
    ),
    "loop_control": (
        "Todas las pruebas siguen pasando cuando `{before}` se convierte en `{after}` "
        "en {where}. Ninguna prueba observa que el bucle pare o continúe de forma distinta."
    ),
    "except_swallow": (
        "Todas las pruebas siguen pasando cuando el cuerpo del manejador de excepciones "
        "pasa a ser `pass` en {where}. Ninguna prueba provoca la excepción y comprueba la recuperación."
    ),
    "llm": (
        "Todas las pruebas siguen pasando con el error propuesto por el LLM en {where}: "
        "`{before}` -> `{after}`."
    ),
    "call_swap": (
        "Todas las pruebas siguen pasando cuando `{before}` se sustituye por `{after}` "
        "en {where}. Ninguna prueba cubre entradas en las que la llamada intercambiada "
        "produce un resultado distinto."
    ),
}

BOUNDARY_HINTS_ES = {
    (">", ">="): "el caso de igualdad (el propio valor límite)",
    (">=", ">"): "el caso de igualdad (el propio valor límite)",
    ("<", "<="): "el caso de igualdad (el propio valor límite)",
    ("<=", "<"): "el caso de igualdad (el propio valor límite)",
    ("==", "!="): "el caso en que ambos lados son iguales",
    ("!=", "=="): "el caso en que ambos lados difieren",
    ("in", "not in"): "el caso en que el elemento pertenece a la colección",
    ("not in", "in"): "el caso en que el elemento no pertenece a la colección",
    ("is", "is not"): "el caso en que ambos lados son el mismo objeto",
    ("is not", "is"): "el caso en que ambos lados son objetos distintos",
}


def normalize_locale(locale: str | None) -> str:
    value = (locale or "en").strip().lower()
    return value if value in SUPPORTED_LOCALES else "en"


def t(locale: str, key: str, default: str | None = None) -> str:
    if normalize_locale(locale) == "es":
        return LABELS["es"].get(key, default if default is not None else key)
    return default if default is not None else key


def localize_verdict(verdict: str, score: int, locale: str) -> str:
    if normalize_locale(locale) != "es":
        return verdict
    if score >= 80:
        return LABELS["es"]["verdict_strong"]
    if score >= 50:
        return LABELS["es"]["verdict_needs"]
    return LABELS["es"]["verdict_weak"]


def explanation_es(
    operator: str,
    before: str,
    after: str,
    where: str,
    extra: dict[str, Any] | None = None,
) -> str | None:
    template = EXPLANATIONS_ES.get(operator)
    if template is None:
        return None
    hint = BOUNDARY_HINTS_ES.get(
        ((extra or {}).get("from_op"), (extra or {}).get("to_op")),
        "el caso límite",
    )
    return template.format(before=before, after=after, where=where, hint=hint)


def executive_summary_es(
    total: int,
    killed: int,
    valid: int,
    survived: int,
    score: int,
    incremental: bool,
    comparison: dict[str, Any] | None,
) -> str:
    if total == 0 and incremental:
        return (
            "No hay código mutable cambiado en este diff, así que no hay nada "
            "que mutar en modo incremental."
        )
    lines = [
        f"Mutante inyectó {total} errores realistas y la suite de pruebas eliminó "
        f"{killed} de {valid} mutantes válidos (puntuación de mutación {score}%)."
    ]
    if survived:
        lines.append(
            f"{survived} mutante(s) sobrevivieron, lo que significa que las pruebas "
            "siguen pasando con esos errores presentes. Empieza por la lista de "
            "mutantes supervivientes y por las pruebas de detección verificadas."
        )
    else:
        lines.append(
            "No sobrevivió ningún mutante: las pruebas detectaron todos los "
            "errores inyectados en esta ejecución."
        )
    if comparison:
        delta = comparison.get("delta", 0)
        if delta > 0:
            trend = f"ha subido {delta} puntos"
        elif delta < 0:
            trend = f"ha bajado {abs(delta)} puntos"
        else:
            trend = "se mantiene igual"
        lines.append(
            f"Comparado con la ejecución anterior "
            f"({comparison.get('previous_score')}%), la puntuación {trend}."
        )
    return " ".join(lines)
