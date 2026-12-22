"""Scraper de Idealista: titulo y precio de cada anuncio."""

from .parser import Listing, parse_html, parse_listings

__all__ = ["Listing", "parse_html", "parse_listings"]
__version__ = "0.1.0"
