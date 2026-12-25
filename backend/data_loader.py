import json
import math
from pathlib import Path
from typing import Iterable, Optional

# Project root: twiggy-genie/
BASE_DIR = Path(__file__).resolve().parent.parent
DATASET_DIR = BASE_DIR / "dataset"


def load_json(filename: str):
    file_path = DATASET_DIR / filename

    if not file_path.exists():
        raise FileNotFoundError(
            f"Dataset file not found: {file_path}"
        )

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


restaurants = load_json("restaurants.json")
dishes = load_json("dishes.json")

# Fast restaurant lookup by ID (case-insensitive)
restaurant_by_id = {
    restaurant["id"].upper(): restaurant
    for restaurant in restaurants
}

# Fast dish lookup by ID (case-insensitive)
dish_by_id = {
    dish["id"].upper(): dish
    for dish in dishes
}

# Fast menu lookup by restaurant ID (case-insensitive)
menu_by_restaurant: dict[str, list[dict]] = {}

for dish in dishes:
    menu_by_restaurant.setdefault(
        dish["restaurant_id"].upper(), []
    ).append(dish)


# Default city center coordinates derived from restaurant locations
CITY_CENTERS: dict[str, tuple[float, float]] = {}
for _city in sorted({r["city"] for r in restaurants if r.get("city")}):
    _city_rs = [r for r in restaurants if r.get("city") == _city]
    _avg_lat = sum(float(r["lat"]) for r in _city_rs) / len(_city_rs)
    _avg_lng = sum(float(r["lng"]) for r in _city_rs) / len(_city_rs)
    CITY_CENTERS[_city.lower()] = (_avg_lat, _avg_lng)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Calculate distance in kilometers between two GPS coordinates."""
    r = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlng = math.radians(lng2 - lng1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlng / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return r * c


def estimate_travel_minutes(
    restaurant: dict,
    user_lat: Optional[float] = None,
    user_lng: Optional[float] = None,
) -> int:
    """Estimate travel time in minutes from restaurant coords to user/city center."""
    if user_lat is None or user_lng is None:
        city_key = str(restaurant.get("city", "")).lower()
        center = CITY_CENTERS.get(city_key)
        if not center:
            return 10
        user_lat, user_lng = center

    try:
        dist_km = haversine_km(
            float(restaurant["lat"]),
            float(restaurant["lng"]),
            float(user_lat),
            float(user_lng),
        )
    except (KeyError, TypeError, ValueError):
        return 10

    # Assume ~24 km/h average city delivery speed + 4 min pickup/handoff
    return max(4, min(25, round(dist_km * 2.5 + 4)))


def estimate_eta_minutes(
    restaurant: dict,
    prep_minutes: Optional[int],
    user_lat: Optional[float] = None,
    user_lng: Optional[float] = None,
) -> int:
    prep = int(prep_minutes if prep_minutes is not None else 15)
    return prep + estimate_travel_minutes(restaurant, user_lat, user_lng)


def normalize_restaurant_id(restaurant_id: str) -> str:
    rid = str(restaurant_id or "").strip().upper()
    if rid.isdigit():
        return f"R{int(rid):03d}"
    return rid


def normalize_dish_id(dish_id: str) -> str:
    did = str(dish_id or "").strip().upper()
    if did.isdigit():
        return f"D{int(did):04d}"
    return did


def get_restaurant(restaurant_id: str):
    return restaurant_by_id.get(normalize_restaurant_id(restaurant_id))


def get_dish(dish_id: str):
    return dish_by_id.get(normalize_dish_id(dish_id))


def get_menu(restaurant_id: str):
    return menu_by_restaurant.get(normalize_restaurant_id(restaurant_id), [])


def normalize_allergens(values: Optional[Iterable[str] | str]) -> set[str]:
    if not values:
        return set()
    if isinstance(values, str):
        raw = [part.strip().lower() for part in values.split(",")]
    else:
        raw = [str(part).strip().lower() for part in values]
    return {item for item in raw if item}


def dish_matches_diet(dish: dict, diet: Optional[str]) -> bool:
    if not diet:
        return True
    d = str(diet).strip().lower()
    if not d:
        return True
    veg_type = str(dish.get("veg_type", "")).strip().lower()
    if d in {"veg", "vegetarian"}:
        return veg_type == "veg"
    if d == "jain":
        return veg_type == "veg" and bool(dish.get("jain_friendly", False))
    if d in {"egg", "eggetarian"}:
        return veg_type in {"veg", "egg"}
    if d in {"nonveg", "non-veg", "non_veg", "nonvegetarian"}:
        return veg_type in {"veg", "egg", "nonveg"}
    return True


def filter_menu_items(
    restaurant: dict,
    veg_type: Optional[str] = None,
    diet: Optional[str] = None,
    jain_friendly: Optional[bool] = None,
    max_price: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_spice: Optional[int] = None,
    exclude_allergens: Optional[Iterable[str] | str] = None,
    max_eta_minutes: Optional[int] = None,
    query: Optional[str] = None,
    user_lat: Optional[float] = None,
    user_lng: Optional[float] = None,
) -> list[dict]:
    """Filter a restaurant's menu and attach computed eta_minutes to each dish."""
    excluded = normalize_allergens(exclude_allergens)
    q = (query or "").strip().lower()
    vt = (veg_type or "").strip().lower()
    if vt == "vegetarian":
        vt = "veg"
    elif vt in {"non-veg", "non_veg", "nonvegetarian"}:
        vt = "nonveg"

    travel = estimate_travel_minutes(restaurant, user_lat, user_lng)
    filtered = []

    for dish in get_menu(restaurant["id"]):
        if vt and str(dish.get("veg_type", "")).strip().lower() != vt:
            continue

        if diet and not dish_matches_diet(dish, diet):
            continue

        if jain_friendly is True and not dish.get("jain_friendly", False):
            continue
        if jain_friendly is False and dish.get("jain_friendly", False):
            continue

        if max_price is not None and int(dish.get("price", 0)) > max_price:
            continue

        spice = int(dish.get("spice_level", 0))
        if min_spice is not None and spice < min_spice:
            continue
        if max_spice is not None and spice > max_spice:
            continue

        dish_allergens_raw = dish.get("allergens")
        if excluded:
            if dish_allergens_raw is None:
                # Unknown allergen data cannot be treated as safe
                continue
            dish_allergens = normalize_allergens(dish_allergens_raw)
            if excluded.intersection(dish_allergens):
                continue

        if q and q not in str(dish.get("name", "")).lower():
            continue

        eta = int(dish.get("prep_minutes", 15)) + travel
        if max_eta_minutes is not None and eta > max_eta_minutes:
            continue

        enriched = dict(dish)
        enriched["eta_minutes"] = eta
        enriched["travel_minutes"] = travel
        filtered.append(enriched)

    return filtered


def filter_restaurants(
    city: Optional[str] = None,
    cuisine: Optional[str] = None,
    query: Optional[str] = None,
    min_rating: Optional[float] = None,
    is_open: Optional[bool] = None,
    max_price_band: Optional[int] = None,
    diet: Optional[str] = None,
    veg_type: Optional[str] = None,
    exclude_allergens: Optional[Iterable[str] | str] = None,
    max_price: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_eta_minutes: Optional[int] = None,
    user_lat: Optional[float] = None,
    user_lng: Optional[float] = None,
) -> list[dict]:
    """Filter restaurants using restaurant attributes and optional dish-level constraints."""
    city_norm = (city or "").strip().lower()
    cuisine_norm = (cuisine or "").strip().lower()
    query_norm = (query or "").strip().lower()
    excluded = normalize_allergens(exclude_allergens)

    has_dish_filters = any([
        bool((diet or "").strip()),
        bool((veg_type or "").strip()),
        bool(excluded),
        max_price is not None,
        min_spice is not None,
        max_eta_minutes is not None,
    ])

    results = []

    for restaurant in restaurants:
        if city_norm and str(restaurant.get("city", "")).strip().lower() != city_norm:
            continue

        if cuisine_norm and cuisine_norm not in str(restaurant.get("cuisine", "")).lower():
            continue

        if min_rating is not None and float(restaurant.get("rating", 0)) < min_rating:
            continue

        if is_open is not None and bool(restaurant.get("is_open", True)) != is_open:
            continue

        if max_price_band is not None and int(restaurant.get("price_band", 4)) > max_price_band:
            continue

        name_matches = False
        if query_norm:
            haystack = " ".join([
                str(restaurant.get("name", "")),
                str(restaurant.get("cuisine", "")),
                str(restaurant.get("id", "")),
            ]).lower()
            name_matches = query_norm in haystack

        matching_dishes = filter_menu_items(
            restaurant=restaurant,
            veg_type=veg_type,
            diet=diet,
            max_price=max_price,
            min_spice=min_spice,
            exclude_allergens=excluded,
            max_eta_minutes=max_eta_minutes,
            query=query_norm if (query_norm and not name_matches) else None,
            user_lat=user_lat,
            user_lng=user_lng,
        )

        if query_norm and not name_matches and not matching_dishes:
            continue

        if has_dish_filters and not matching_dishes:
            continue

        travel = estimate_travel_minutes(restaurant, user_lat, user_lng)
        menu_for_stats = matching_dishes if matching_dishes else get_menu(restaurant["id"])
        min_prep = min((int(d.get("prep_minutes", 15)) for d in menu_for_stats), default=15)
        avg_prep = round(
            sum(int(d.get("prep_minutes", 15)) for d in menu_for_stats) / len(menu_for_stats)
        ) if menu_for_stats else 15
        min_dish_price = min((int(d.get("price", 0)) for d in menu_for_stats), default=0)

        enriched = dict(restaurant)
        enriched["travel_minutes"] = travel
        enriched["eta_minutes"] = min_prep + travel
        enriched["avg_eta_minutes"] = avg_prep + travel
        enriched["min_dish_price"] = min_dish_price
        if has_dish_filters or (query_norm and not name_matches):
            enriched["matching_dish_count"] = len(matching_dishes)

        results.append(enriched)

    # Sort best-rated first for consistent, helpful ordering
    results.sort(key=lambda r: (-float(r.get("rating", 0)), str(r.get("id", ""))))
    return results


def dataset_stats():
    return {
        "restaurants": len(restaurants),
        "dishes": len(dishes),
        "cities": sorted({
            restaurant["city"]
            for restaurant in restaurants
        }),
        "cuisines": sorted({
            restaurant["cuisine"]
            for restaurant in restaurants
        }),
    }
