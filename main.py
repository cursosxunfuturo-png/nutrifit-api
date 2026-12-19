from fastapi import FastAPI
from pydantic import BaseModel
from typing import List, Optional
import httpx
import json
import difflib
from datetime import datetime

app = FastAPI(title="Nutrifit Price API")

# URLs de EasyCompra (se regeneran cada día a las 06:00 UTC)
DATA_URLS = {
    "Mercadona": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/mercadona.json",
    "Carrefour": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/carrefour.json",
    "Dia": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/dia.json",
    "Lidl": "https://raw.githubusercontent.com/elopositor/EasyCompra-datos/main/lidl.json"
}

# Cache para no descargar los datos en cada petición
_cached_data = {}
_last_update = None

class IngredienteInput(BaseModel):
    nombre: str
    cantidad: float

class OpcionPrecio(BaseModel):
    supermercado: str
    producto: str
    precio: float
    ean: Optional[str] = None

class ResultadoBusqueda(BaseModel):
    ingrediente: str
    cantidad: float
    mejor_opcion: Optional[OpcionPrecio] = None
    alternativas: List[OpcionPrecio] = []

def normalizar_texto(texto: str) -> str:
    """Normaliza texto para comparar: minúsculas, sin acentos, sin espacios extra"""
    texto = texto.lower().strip()
    # Quitar acentos básicos
    texto = texto.replace("á", "a").replace("é", "e").replace("í", "i")
    texto = texto.replace("ó", "o").replace("ú", "u")
    texto = texto.replace("ñ", "n")
    # Quitar caracteres especiales
    texto = "".join(c for c in texto if c.isalnum() or c.isspace())
    # Quitar espacios extra
    texto = " ".join(texto.split())
    return texto

def buscar_similar(nombre_buscado: str, productos: dict) -> List[dict]:
    """Busca productos que coincidan o sean similares al nombre buscado"""
    nombre_normalizado = normalizar_texto(nombre_buscado)
    coincidencias = []
    
    for prod_name, prod_data in productos.items():
        prod_normalizado = normalizar_texto(prod_name)
        
        # 1. Búsqueda exacta o parcial
        if nombre_normalizado in prod_normalizado or prod_normalizado in nombre_normalizado:
            precio = prod_data.get("unit_price")
            if precio:
                coincidencias.append({
                    "producto": prod_data,
                    "score": 100  # máxima prioridad
                })
        else:
            # 2. Búsqueda por similitud (levenshtein simplificado)
            ratio = difflib.SequenceMatcher(None, nombre_normalizado, prod_normalizado).ratio()
            if ratio > 0.6:  # umbral de similitud
                precio = prod_data.get("unit_price")
                if precio:
                    coincidencias.append({
                        "producto": prod_data,
                        "score": ratio * 100
                    })
    
    # Ordenar por mejor puntuación
    coincidencias.sort(key=lambda x: x["score"], reverse=True)
    return coincidencias

def cargar_base_datos():
    """Carga los datos de EasyCompra si no están en cache"""
    global _cached_data, _last_update
    
    # Si ya tenemos datos actualizados (< 1 hora), los reutilizamos
    if _cached_data and _last_update:
        if (datetime.utcnow() - _last_update).total_seconds() < 3600:
            return _cached_data
    
    base = {}
    
    async def fetch_all():
        async with httpx.AsyncClient(timeout=30.0) as client:
            tasks = {}
            for supermarket, url in DATA_URLS.items():
                tasks[supermarket] = client.get(url)
            
            responses = await client.fetch_all(tasks.values())
            supermarkets = tasks.keys()
            
            for supermarket, response in zip(supermarkets, responses):
                try:
                    products = response.json()
                    base[supermarket] = {}
                    for p in products:
                        name = p.get("name", "").lower().strip()
                        if name:
                            base[supermarket][name] = p
                except:
                    pass  # Si falla un supermercado, sigue con los demás
    
    import asyncio
    asyncio.run(fetch_all())
    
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
    """Comprueba si los datos están actualizados"""
    return {
        "ultimo_refresh": _last_update.isoformat() if _last_update else "Nunca",
        "supermercados_disponibles": list(_cached_data.keys()) if _cached_data else [],
        "productos_totales": sum(len(v) for v in _cached_data.values()) if _cached_data else 0
    }

@app.post("/buscar-precios", response_model=dict)
def buscar_precios(input_data: dict):
    """
    Busca precios de ingredientes en los supermercados.
    
    Input esperado:
    {
        "ingredientes": [
            {"nombre": "yogur natural", "cantidad": 4},
            {"nombre": "pechuga de pollo", "cantidad": 0.5}
        ],
        "supermercados": ["Mercadona", "Carrefour", "Lidl"]  // opcional, usa todos si no se indica
    }
    """
    ingredientes = input_data.get("ingredientes", [])
    supermercados_filtro = input_data.get("supermercados", list(DATA_URLS.keys()))
    
    if not supermercados_filtro:
        supermercados_filtro = list(DATA_URLS.keys())
    
    # Cargar base de datos
    base = cargar_base_datos()
    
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
                mejores_precios.append(OpcionPrecio(
                    supermercado=supermarket,
                    producto=prod["name"],
                    precio=prod["unit_price"],
                    ean=prod.get("ean")
                ))
        
        # Ordenar por precio
        mejores_precios.sort(key=lambda x: x.precio)
        
        resultado = {
            "ingrediente": nombre,
            "cantidad": cantidad,
            "mejor_opcion": mejores_precios[0].dict() if mejores_precios else None,
            "alternativas": [p.dict() for p in mejores_precios]
        }
        
        resultados.append(resultado)
    
    return {
        "resultados": resultados,
        "timestamp": datetime.utcnow().isoformat()
    }
