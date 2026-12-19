from fastapi import FastAPI
from pydantic import BaseModel
from typing import List, Optional
import httpx
import difflib
from datetime import datetime

app = FastAPI(title="Nutrifit Price API")

DATA_URLS = {
    "Mercadona": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/mercadona.json",
    "Carrefour": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/carrefour.json",
    "Dia": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/dia.json",
    "Lidl": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/lidl.json"
}

_cached_data = {}
_last_update = None

class IngredienteInput(BaseModel):
    nombre: str
    cantidad: float

def normalizar_texto(texto: str) -> str:
    texto = texto.lower().strip()
    texto = texto.replace("á", "a").replace("é", "e").replace("í", "i")
    texto = texto.replace("ó", "o").replace("ú", "u").replace("ñ", "n")
    texto = "".join(c for c in texto if c.isalnum() or c.isspace())
    texto = " ".join(texto.split())
    return texto

def buscar_similar(nombre_buscado: str, productos: dict) -> List[dict]:
    nombre_normalizado = normalizar_texto(nombre_buscado)
    coincidencias = []
    for prod_name, prod_data in productos.items():
        prod_normalizado = normalizar_texto(prod_name)
        if nombre_normalizado in prod_normalizado or prod_normalizado in nombre_normalizado:
            precio = prod_data.get("unit_price")
            if precio:
                coincidencias.append({"producto": prod_data, "score": 100})
        else:
            ratio = difflib.SequenceMatcher(None, nombre_normalizado, prod_normalizado).ratio()
            if ratio > 0.6:
                precio = prod_data.get("unit_price")
                if precio:
                    coincidencias.append({"producto": prod_data, "score": ratio * 100})
    coincidencias.sort(key=lambda x: x["score"], reverse=True)
    return coincidencias

def cargar_base_datos_sync():
    global _cached_data, _last_update
    if _cached_data and _last_update:
        if (datetime.utcnow() - _last_update).total_seconds() < 3600:
            return _cached_data
    
    base = {}
    with httpx.Client(timeout=30.0) as client:
        for supermarket, url in DATA_URLS.items():
            try:
                response = client.get(url)
                products = response.json()
                base[supermarket] = {}
                for p in products:
                    name = p.get("name", "").lower().strip()
                    if name:
                        base[supermarket][name] = p
            except Exception as e:
                print(f"Error cargando {supermarket}: {e}")
    
    _cached_data = base
    _last_update = datetime.utcnow()
    return base

@app.get("/")
def raiz():
    return {
        "mensaje": "Nutrifit Price API funcionando",
        "endpoints": ["/buscar-precios", "/estado"],
        "supermercados": list(DATA_URLS.keys())
    }

@app.get("/estado")
def estado():
    return {
        "ultimo_refresh": _last_update.isoformat() if _last_update else "Nunca",
        "supermercados_disponibles": list(_cached_data.keys()) if _cached_data else [],
        "productos_totales": sum(len(v) for v in _cached_data.values()) if _cached_data else 0
    }

@app.post("/buscar-precios")
def buscar_precios(input_data: dict):
    ingredientes = input_data.get("ingredientes", [])
    supermercados_filtro = input_data.get("supermercados", list(DATA_URLS.keys()))
    
    if not supermercados_filtro:
        supermercados_filtro = list(DATA_URLS.keys())
    
    base = cargar_base_datos_sync()
    resultados = []
    
    for ing in ingredientes:
        nombre = ing["nombre"]
        cantidad = ing.get("cantidad", 1)
        mejores_precios = []
        
        for supermarket in supermercados_filtro:
            if supermarket not in base:
                continue
            productos = base[supermarket]
            coincidencias = buscar_similar(nombre, productos)
            if coincidencias:
                mejor = coincidencias[0]
                prod = mejor["producto"]
                mejores_precios.append({
                    "supermercado": supermarket,
                    "producto": prod["name"],
                    "precio": prod["unit_price"],
                    "ean": prod.get("ean")
                })
        
        mejores_precios.sort(key=lambda x: x["precio"])
        
        resultado = {
            "ingrediente": nombre,
            "cantidad": cantidad,
            "mejor_opcion": mejores_precios[0] if mejores_precios else None,
            "alternativas": mejores_precios
        }
        resultados.append(resultado)
    
    return {"resultados": resultados, "timestamp": datetime.utcnow().isoformat()}
