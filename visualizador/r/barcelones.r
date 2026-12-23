# Igual que plot_original.r, pero leyendo los anuncios desde Supabase (tabla listings)
# en lugar del CSV de GitHub.
#
# Requiere un .env (en esta carpeta, en visualizador/ o en la raiz del repo) con SUPABASE_URL y
# SUPABASE_ANON_KEY (o SUPABASE_KEY): la tabla tiene lectura publica por RLS.
#
# Uso, desde visualizador/:  Rscript r/barcelones.r
#
# install.packages(c("httr2", "jsonlite", "stringi"))

# Libraries
# ===================================
library(httr2)
library(dplyr)
library(ggplot2)
library(ggdist)
library(ggtext)
library(scales)
library(grid)

# Config
# ===================================
read_dotenv <- function(path) {
  if (!file.exists(path)) return(invisible())
  for (line in trimws(readLines(path, warn = FALSE, encoding = "UTF-8"))) {
    if (line == "" || startsWith(line, "#") || !grepl("=", line, fixed = TRUE)) next
    name  <- trimws(sub("=.*$", "", line))
    value <- trimws(sub("^[^=]*=", "", line))
    value <- gsub("^[\"']|[\"']$", "", value)
    if (Sys.getenv(name) == "") do.call(Sys.setenv, setNames(list(value), name))
  }
}
for (f in c(".env", "../.env", "../../.env")) read_dotenv(f)

supabase_url   <- sub("/+$", "", Sys.getenv("SUPABASE_URL"))
supabase_key   <- Sys.getenv("SUPABASE_ANON_KEY", Sys.getenv("SUPABASE_KEY"))
supabase_table <- Sys.getenv("SUPABASE_TABLE", "listings")
if (supabase_url == "" || supabase_key == "") {
  stop("Faltan SUPABASE_URL y/o SUPABASE_ANON_KEY (define un .env en la raiz del repositorio)")
}

output_file <- "out/Barcelones.jpeg"

# Extract Data
# ===================================
# Descarga paginada (PostgREST devuelve como maximo 1000 filas por peticion)
fetch_listings <- function(select, filters = list(), page_size = 1000) {
  pages <- list()
  offset <- 0
  repeat {
    req <- request(paste0(supabase_url, "/rest/v1/", supabase_table)) %>%
      req_headers(apikey = supabase_key, Authorization = paste("Bearer", supabase_key)) %>%
      req_url_query(select = select, !!!filters,
                    order = "id", limit = page_size, offset = offset)
    chunk <- req %>% req_perform() %>% resp_body_json(simplifyVector = TRUE)
    if (length(chunk) == 0) break
    pages[[length(pages) + 1]] <- chunk
    if (nrow(chunk) < page_size) break
    offset <- offset + page_size
  }
  bind_rows(pages)
}

raw <- fetch_listings(
  select  = "id,price_amount,province,city,postal_code",
  filters = list(price_amount = "not.is.null")
)

# La tabla no guarda la comarca: el Barcelones se define por municipio (Barcelona,
# L'Hospitalet, Badalona, Santa Coloma y Sant Adria). Solo si falta el municipio se usa
# el codigo postal (08001-08042 y 08901-08930), porque el CP de la tabla no es fiable.
barcelones_cities <- c("barcelona", "l'hospitalet de llobregat", "hospitalet de llobregat",
                       "badalona", "santa coloma de gramenet", "sant adria de besos")
normalize <- function(x) {
  tolower(stringi::stri_trans_general(x, "Latin-ASCII"))
}

df <- raw %>%
  mutate(
    price = as.numeric(price_amount),
    cp = suppressWarnings(as.integer(postal_code)),
    in_barcelones = case_when(
      !is.na(city) & city != "" ~ normalize(city) %in% barcelones_cities,
      TRUE ~ (cp >= 8001 & cp <= 8042) | (cp >= 8901 & cp <= 8930)
    )
  ) %>%
  filter(in_barcelones, !is.na(price), price < 3000) %>%
  select(province, city, price)

if (nrow(df) == 0) stop("No hay anuncios del Barcelones con precio < 3000 en Supabase")

# Transform Data
# ===================================
# Define values
min_price <- 0
cheaper_price <- 800
median_price <- median(df$price, na.rm = TRUE)
max_price <- 3000
total_announcements <- nrow(df)

# Calculate extra label values
mid1 <- (cheaper_price + min_price) / 2
announcements1 <- nrow(df %>% filter(price > min_price & price <= cheaper_price))
mid2 <- (median_price + cheaper_price) / 2
announcements2 <- nrow(df %>% filter(price > cheaper_price & price <= median_price))
mid3 <- (max_price + median_price) / 2
announcements3 <- nrow(df %>% filter(price > median_price & price <= max_price))

# Show data
print(head(df))

# Plot Data
# ===================================
gg <- df %>%
  # Create ggplot
  ggplot(aes(x = price, fill = after_stat(case_when(
    x <= cheaper_price ~ "cheaper",
    x <= median_price ~ "median",
    TRUE ~ "expensive"
  )))) +
  # Define type of plot
  geom_dots(
    smooth = smooth_bounded(adjust = 0.6),
    side = "both",
    color = NA,
    dotsize = 0.8,
    stackratio = 1.3
  ) +
  # Configure XY Axis
  scale_x_continuous(
    limits = c(min_price, max_price),
    breaks = seq(min_price, max_price, by = 200),
    labels = scales::comma_format()
  ) +
  scale_y_continuous(breaks = NULL) +
  # Configure Titles and Captions
  labs(
    title = "Pisos ofertados en Idealista por menos de 3.000 euros",
    subtitle = "Anuncios en la comarca del Barcelonès",
    x = "Precio (€)",
    caption = paste0(
      "**Fuente**: Idealista (datos en Supabase)<br>
      **Notas**: Cada bola representa un anuncio"
    )
  ) +
  # Configure elements theme
  theme_minimal() +
  theme(
    plot.title = element_text(size = 16, face = "bold"),
    plot.subtitle = element_text(size = 12, face = "plain"),
    axis.title.x = element_text(size = 9, face = "bold"),
    axis.title.y = element_blank(),
    panel.grid.major.x = element_blank(),
    panel.grid.minor.x = element_blank(),
    panel.grid.major.y = element_blank(),
    panel.grid.minor.y = element_blank(),
    legend.position = "none",
    plot.caption = element_markdown(size = 8, hjust = 0)
  ) +
  # Configure fill colors after_stats
  scale_fill_manual(values = c(
    "cheaper" = "#ffc939",
    "median" = "#a8c2d2",
    "expensive" = "#477794"
  )) +
  # Plot Vertical And Horizontal lines
  geom_hline(yintercept = 0, linetype = "solid", color = "grey", linewidth = 0.5) +
  geom_vline(xintercept = cheaper_price, color = "#9c7a1f", linetype = "dotted", linewidth = 0.25) +
  geom_vline(xintercept = median_price, color = "#477794", linetype = "dotted", linewidth = 0.25) +
  # Annotate: City and adds
  annotate("text",
           x = 0, y = 0.05,
           label = "Barcelonès",
           size = 4, color = "black", fontface = "bold", hjust = 0) +
  annotate("text",
           x = 0, y = -0.08,
           label = paste("Total anuncios:\n", comma(total_announcements)),
           size = 3.5, color = "black", fontface = "plain", hjust = 0) +
  # Annotate G1: Cheap adds
  annotate(geom = "label",
           x = mid1, y = 0.8,
           label = paste(comma(announcements1), "pisos"),
           size = 4, color = "black", fontface = "plain",
           fill = "#a68221", alpha = 0.3, linewidth = 0) +
  annotate(geom = "text",
           x = mid1, y = 0.73,
           label = paste("Entre", comma(min_price), "y", comma(cheaper_price), "(€)"),
           size = 3, color = "#909090") +
  # Annotate G2: Median adds
  annotate(geom = "label",
           x = mid2, y = 0.8,
           label = paste(comma(announcements2), "pisos"),
           size = 4, color = "black", fontface = "plain",
           fill = "grey", alpha = 0.3, linewidth = 0) +
  annotate(geom = "text",
           x = mid2, y = 0.73,
           label = paste("Entre", comma(cheaper_price), "y", comma(median_price), "(€)"),
           size = 3, color = "#909090") +
  # Annotate G3: Expensive adds
  annotate(geom = "label",
           x = mid3, y = 0.8,
           label = paste(comma(announcements3), "pisos"),
           size = 4, color = "black", fontface = "plain",
           fill = "#477794", alpha = 0.3, linewidth = 0) +
  annotate(geom = "text",
           x = mid3, y = 0.73,
           label = paste("Entre", comma(median_price), "y", comma(max_price), "(€)"),
           size = 3, color = "#909090") +
  # Allow extra elements
  coord_cartesian(clip = "off")

# Saving Plot
dir.create(dirname(output_file), showWarnings = FALSE, recursive = TRUE)
ggsave(output_file, plot = gg, dpi = 300, width = 10, height = 6)
message("Guardado en ", normalizePath(output_file))
