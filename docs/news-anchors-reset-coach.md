# Curated anchors for a weight-loss coach workspace (Elad Rosenberg, Reset Method)

Read by `tce.news.anchors.build_anchor_index` for any workspace whose lane profile
is `reset_coach` (TCE_WORKSPACE_LANE_PROFILES). For those workspaces this file
REPLACES `news-anchors.md`, and the anchors derived from this box's settings and
repos (Ziv's vendors, model ids, Kivi repos) are not built at all. Owner workspaces
never read this file.

Format is the same as `news-anchors.md`: `## <anchor kind>` then `- <term>`.
Matching is whole-word on the normalised title and summary, so plurals are listed
on purpose ("drink" does not match "drinks").

`client_solution` is a strong kind: one hit is enough. Here it means a story his
"The calories you don't see" lane follows: calories in a food or a drink, a new drink
or menu, a protein product, a dietitian's view, a food trend, cravings and diet culture.
`problem_pattern` needs two independent hits, so it holds the broad food words that
only count together ("a new menu" plus "donuts").

Never add "weight", "weight loss", "obesity", "fat", a weight-loss drug or a disease as
an anchor of either kind: drug and health headlines would fill the 10 appraisals a day,
and his lane never touches them. Never add a brand, a bare place or a person's name.
Every term of either kind has a standing fact of the same kind in
scripts/seed_elad_lanes.py (a test enforces it).

## client_solution
- calories
- calorie
- low-calorie
- low calorie
- high-calorie
- calorie count
- calorie counts
- hidden calories
- calorie-dense
- healthy halo
- liquid calories
- sugary drinks
- sugary drink
- frappuccino
- frappuccinos
- holiday drink
- holiday drinks
- winter drinks
- winter menu
- winter menus
- smoothie
- smoothies
- milkshake
- milkshakes
- creamer
- creamers
- protein coffee
- protein coffees
- portion size
- portion sizes
- serving size
- serving sizes
- lean beef
- lean meat
- ribeye
- sirloin
- high-protein
- high protein
- protein bar
- protein bars
- protein shake
- protein shakes
- protein snack
- protein snacks
- protein-packed
- lean protein
- cottage cheese
- greek yogurt
- skyr
- protein craze
- zero sugar
- zero-sugar
- sugar-free
- diet soda
- low-fat
- fat-free
- air fryer
- healthy swap
- healthy swaps
- food swap
- food swaps
- dietitian
- dietitians
- registered dietitian
- nutritionist
- nutritionists
- food trend
- food trends
- viral food
- cravings
- sugar cravings
- food cravings
- late-night snacking
- emotional eating
- stress eating
- mindful eating
- diet culture
- yo-yo dieting
- crash diet
- crash diets
- intermittent fasting
- cheat day
- cheat meal
- hunger cues
- satiety

## problem_pattern
- drink
- drinks
- coffee
- latte
- lattes
- soda
- juice
- cocktail
- cocktails
- beverage
- beverages
- menu
- pastry
- pastries
- croissant
- croissants
- donut
- donuts
- doughnut
- doughnuts
- cookie
- cookies
- cake
- pizza
- pasta
- bagel
- bagels
- dessert
- desserts
- restaurant
- restaurants
- fast food
- protein
- snack
- snacks
- breakfast
- yogurt
- chicken
- healthy
- healthier
- healthiest
- nuts
- avocado
- olive oil
- granola
- salad
- salads
- steak
- beef
- burger
- burgers
- chocolate
- candy
- sweets
- treat
- treats
- snacking
- diet
- dieting
- fasting
