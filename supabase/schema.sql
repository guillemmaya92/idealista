-- Tabla de anuncios de Idealista en Supabase.
-- Ejecutar una vez en el editor SQL del panel de Supabase (Dashboard -> SQL Editor -> New query).

create table if not exists public.listings (
    id            bigint primary key,
    title         text not null default '',
    price_amount  numeric(12, 2),
    price_previous text,
    rooms         integer,
    size_m2       double precision,
    tenants       integer,
    "floor"       text,
    published     text,
    description   text,
    tags          text,
    province      text,
    city          text,
    neighborhood  text,
    postal_code   text,
    scraped_at    timestamptz not null default now(),
    updated_at    timestamptz not null default now()
);

create index if not exists listings_province_city_idx on public.listings (province, city);
create index if not exists listings_postal_code_idx on public.listings (postal_code);
create index if not exists listings_updated_at_idx on public.listings (updated_at desc);

-- Al actualizar una fila se refresca updated_at.
create or replace function public.listings_touch_updated_at()
returns trigger language plpgsql as $$
begin
    new.updated_at := now();
    return new;
end;
$$;

drop trigger if exists listings_touch_updated_at on public.listings;
create trigger listings_touch_updated_at
    before update on public.listings
    for each row execute function public.listings_touch_updated_at();

-- RLS: lectura publica (anon/authenticated) y escritura solo con service_role,
-- que se salta RLS. El script usa la clave service_role, por eso puede escribir.
alter table public.listings enable row level security;

drop policy if exists "listings lectura publica" on public.listings;
create policy "listings lectura publica"
    on public.listings for select
    to anon, authenticated
    using (true);

grant select on table public.listings to anon, authenticated;
grant all on table public.listings to service_role;
