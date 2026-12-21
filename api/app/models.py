import datetime as dt
from typing import Optional

from pydantic import BaseModel, Field


class Point(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class Vehicle(BaseModel):
    """Фактические параметры на этот рейс — по ним строится маршрут."""
    weight_t: float = Field(40, gt=0, le=60, description="фактический вес, т")
    height_m: float = Field(4.0, gt=0, le=5, description="высота, м")
    width_m: float = Field(2.55, gt=0, le=4, description="ширина, м")
    length_m: float = Field(16.5, gt=0, le=30, description="длина, м")
    axle_load_t: float = Field(11.5, gt=0, le=20, description="макс. нагрузка на ось, т")
    axle_count: int = Field(5, ge=2, le=10)
    hazmat: bool = False


class TollParams(BaseModel):
    """Параметры для расчёта e-TOLL — берутся из документов на ТС."""
    gvw_permitted_t: float = Field(40, gt=0, le=60,
                                   description="допустимая полная масса (ДМС) состава, т")
    euro_class: int = Field(6, ge=0, le=6)
    zero_emission: bool = False


class RouteRequest(BaseModel):
    origin: Point
    destination: Point
    via: list[Point] = []
    vehicle: Vehicle = Vehicle()
    toll: TollParams = TollParams()
    language: str = "ru-RU"
    date: Optional[dt.date] = Field(None, description="дата поездки (для тарифа); по умолчанию сегодня")


class SaveRouteRequest(BaseModel):
    name: str = Field("", max_length=80)
    request: RouteRequest
