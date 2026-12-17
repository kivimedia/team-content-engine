# ruff: noqa: E501 - the seed data (pages, prompts) reads better unwrapped
"""Seed Elad Rosenberg's three idea lanes (the `reset_coach` lane profile).

Dry run by default: prints every row it would write and writes nothing. Idempotent:
running it twice with --apply writes nothing the second time.

  lane A  tasty_enough     "Tasty enough, not too tasty": one real page on a food or on
                           nutrition (curated_clip), then his rule for the plate
  lane B  hidden_calories  "The calories you don't see": food and drink in the news, plus
                           standing facts from his own method as anchors
  lane C  consistency      "Consistency, not perfection": questions he answers from his own
                           life and work (story_seed)

Also: the workspace strategy (English, replaces the owner strategy file) and
videos_per_week 5. His creator, voice and brand profiles are seeded by SQL
(scripts/seed_elad_profiles.sql): those models carry no workspace column.

Sources (17-Dec-2026): his 17-Dec call with Ziv (Fathom 213914652, 49:20-59:00): English
for American TikTok first, trend videos like "good / not good" and "good, better, best".
The three pillars, their numbers and their opening lines are his own method as written up
on his pillar page (kmboards.co/ext/elad-content-pillars-r7k2qm, built from his RESET
principles document). His story and reach from eladrosenberg.co.il/livui-sicha/.

Usage (on the VPS, from the app directory):
    PYTHONPATH=src python3 scripts/seed_elad_lanes.py                 # dry run
    PYTHONPATH=src python3 scripts/seed_elad_lanes.py --check         # fetch every feed and page
    PYTHONPATH=src python3 scripts/seed_elad_lanes.py --sample-week   # what a week would draw on
    PYTHONPATH=src python3 scripts/seed_elad_lanes.py --apply         # write
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import sys
import uuid
from datetime import UTC, datetime
from urllib.parse import urlsplit

ELAD_WORKSPACE = "596ad561-0e7f-4cff-aeaf-f3f21c66f5b0"
AUTHOR = "elad-lanes-seed"
VIDEOS_PER_WEEK = 5
# Israel. He keeps Shabbat: the profile's keeps_shabbat skips any schedule from Friday
# 14:00 to the end of Saturday; the weekly run is Sunday morning.
TIMEZONE = "Asia/Jerusalem"
WEEKLY_WEEKDAY = 6  # Sunday (Python weekday numbers: Monday is 0)
PAGE_USER_AGENT = "TCE-seed/1.0 (https://kivimedia.co)"
PAGE_HOST = "en.wikipedia.org"

# --------------------------------------------------------------------------- strategy

STRATEGY_MD = """<!-- tce-strategy: replace -->
# Content strategy - Elad Rosenberg, weight-loss and emotional-eating coach (Reset Method)

## Who it speaks to
American adults who want to lose weight and keep it off without a diet that punishes \
them: people who tried every diet and gained it back, and people who eat when they are \
stressed, bored or tired. English, for American TikTok first.

## Three pillars, 15 ideas a week (5 in each)
5 videos a week, Sunday to Thursday. He keeps Shabbat: nothing is planned for Friday \
evening or Saturday. Each video is 20 to 40 seconds: one idea, one number on the screen, \
the first line said in the first two seconds. He films on his phone with the food or the \
product in front of him.

1. **Tasty enough, not too tasty** (5 a week): the plate. Most of the plate is lean \
protein, every meal. The diet twin: the light version of the same food, when it tastes \
good to you. Healthy does not mean low calorie.
2. **The calories you don't see** (5 a week): where the deficit disappears without \
anyone noticing: drinks, pastries, fatty cuts of meat, restaurant portions. Food and \
drink in the news, and his take.
3. **Consistency, not perfection** (5 a week): the head. The daily pleasure, a slip that \
is not ruin, hungry or habit or emotion. Each idea is a question he answers from his own \
life and work. Never an invented story.

## Trend formats
"Good / not good" (he rates each item in front of him, one reason each), "good, better, \
best" (three versions of the same food, the best choice last) and "this or that" (the \
diet twin side by side). A rating judges the choice for someone losing weight, never the \
food: in his method no food is good or bad and none is forbidden.

## Voice
Warm, direct and a little cheeky. Plain words, short lines, one surprising number. He \
lost 68 kilos (about 150 lbs) himself and has kept it off for almost 16 years: a \
struggle is told in his own first person, never pointed at the viewer.

## Never
- Invent stories, clients, quotes, results or numbers.
- A client's name, weight, photo or health details.
- Tell the viewer they are overweight or fat, or anything negative about their body.
- A before and after, a scale or a weigh-in shot, a close-up of a body part, or pounds \
promised by a date.
- Weight-loss drugs, diseases, medication or medical claims.
- Prices, fees, money, his programs or groups, or anything legal.
- A call to action ("DM me", "link in bio", "comment").
- Politics, war, crime or tragedy.
"""

# --------------------------------------------------------------------------- lane B (news)

# (name, url, kind, tier, vendor). Each answered with 10 to 12 items from the VPS on
# 17-Dec-2026, newest inside the day. Date-ordered like Brant's, Tim's and Chris's
# (`qft=sortbydate="1"`); feeds.unwrap_click_tracker turns each link into the article.
_BING_BY_DATE = "&format=rss&qft=sortbydate%3d%221%22"


def _bing(name: str, query: str) -> tuple[str, str, str, str, str]:
    return (f"Bing News: {name}", f"https://www.bing.com/news/search?q={query}{_BING_BY_DATE}",
            "rss", "1b", "bing news")


FEEDS: list[tuple[str, str, str, str, str | None]] = [
    _bing("calories", "calories"),
    _bing("dietitian", "dietitian"),
    _bing("dietitians", "dietitians"),
    _bing("protein bars", "protein+bar"),
    _bing("high protein snacks", "high+protein+snack"),
    _bing("new drinks on the menu", "new+drink+menu"),
    _bing("Starbucks new drinks", "Starbucks+new+drink"),
    _bing("holiday drinks", "holiday+drink+calories"),
    _bing("viral food trends", "viral+food+trend"),
    _bing("TikTok food trends", "TikTok+food+trend"),
    _bing("cottage cheese", "cottage+cheese"),
    _bing("fast food on a diet", "healthiest+fast+food"),
]

RETIRED_FEEDS: dict[str, str] = {}


def retire_feeds(existing: dict) -> list[str]:
    """Switch off every enabled feed of the workspace that RETIRED_FEEDS names."""
    out = []
    for url, feed in existing.items():
        if url in RETIRED_FEEDS and getattr(feed, "enabled", False):
            feed.enabled = False
            out.append(feed.name)
    return out


# The anchors for lane B. A news item is only citable through a standing fact, so every
# term of docs/news-anchors-reset-coach.md has one here, with the SAME kind. Grouped: one
# fact, several terms. Every fact is his own method (his pillar page, built from his RESET
# principles document) or his own site; every number in them is his.
_HIM = "Elad Rosenberg lost 68 kilos (about 150 lbs) himself and has kept it off for almost 16 years; before that he tried keto, paleo, Atkins and low carb, and each ended in hope, restriction and a rebound. He has coached more than 2,000 people (eladrosenberg.co.il)."
_DRINKS = "Elad's first rule is no drinking calories: juice, sweet coffee drinks and alcohol add calories the body barely notices, on top of the food; water, soda water, tea and zero drinks are free (his Reset Method principles)."
_PASTRY = "Elad pauses pastries in the first month, not forbidden forever, just not yet: a restaurant pasta dish can reach 1,200 calories, a slice of pizza 250 to 400 and a slice of cafe cake 600 to 800 (his Reset Method principles)."
_MEAT = "Elad keeps red meat on the menu in the lean cut: about 130 to 180 calories per 100 grams for a lean cut against about 390 for asado, with the white fat trimmed before cooking (his Reset Method principles)."
_PLATE = "Elad's rule for every meal is that most of the plate is lean protein: it fills you up most, protects muscle, and the body spends 20 to 30 of every 100 protein calories digesting it (his Reset Method principles)."
_TWIN = "Elad's diet twin: when a light version of the same food tastes good to you (a light pita of up to 99 calories, oil spray, light mayonnaise), switch to it; if it does not taste good, nobody forces it (his Reset Method principles)."
_HEALTHY = "Elad teaches that healthy does not mean low calorie: one tablespoon of olive oil is about 120 calories, and nuts, avocado and tahini are healthy and calorie dense (his Reset Method principles)."
_PLEASURE = "Elad gives every client 150 to 250 calories a day for what they love, chocolate included, counted exactly and never saved for tomorrow, so nobody goes through the process feeling deprived (his Reset Method principles)."
_SLIP = "Elad teaches that a slip is not 'I ruined it': no fasting to make up for it and no giving up the rest of the day; the next meal is a normal meal, because weight loss needs consistency, not perfection (his Reset Method principles)."
_HUNGER = "Elad teaches hungry, habit or emotion: hunger builds slowly and almost any food fixes it, habit is tied to a time and a place, emotion comes suddenly and wants something specific; the test is whether you would eat chicken breast and vegetables right now (his Reset Method principles)."

_GROUPS: list[tuple[str, tuple[str, ...], str]] = [
    ("client_solution", ("calories", "calorie", "low-calorie", "low calorie", "high-calorie", "calorie count",
                         "calorie counts", "hidden calories", "calorie-dense", "healthy halo"), _HEALTHY),
    ("client_solution", ("liquid calories", "sugary drinks", "sugary drink", "frappuccino", "frappuccinos",
                         "holiday drink", "holiday drinks", "winter drinks", "winter menu", "winter menus",
                         "smoothie", "smoothies", "milkshake", "milkshakes", "creamer", "creamers",
                         "protein coffee", "protein coffees"), _DRINKS),
    ("client_solution", ("portion size", "portion sizes", "serving size", "serving sizes"), _PASTRY),
    ("client_solution", ("lean beef", "lean meat", "ribeye", "sirloin"), _MEAT),
    ("client_solution", ("high-protein", "high protein", "protein bar", "protein bars", "protein shake",
                         "protein shakes", "protein snack", "protein snacks", "protein-packed", "lean protein",
                         "cottage cheese", "greek yogurt", "skyr", "protein craze"), _PLATE),
    ("client_solution", ("zero sugar", "zero-sugar", "sugar-free", "diet soda", "low-fat", "fat-free",
                         "air fryer", "healthy swap", "healthy swaps", "food swap", "food swaps"), _TWIN),
    ("client_solution", ("dietitian", "dietitians", "registered dietitian", "nutritionist", "nutritionists",
                         "food trend", "food trends", "viral food"), _HIM),
    ("client_solution", ("cravings", "sugar cravings", "food cravings", "late-night snacking", "emotional eating",
                         "stress eating", "mindful eating"), _PLEASURE),
    ("client_solution", ("diet culture", "yo-yo dieting", "crash diet", "crash diets", "intermittent fasting",
                         "cheat day", "cheat meal"), _SLIP),
    ("client_solution", ("hunger cues", "satiety"), _HUNGER),
    ("problem_pattern", ("drink", "drinks", "coffee", "latte", "lattes", "soda", "juice", "cocktail", "cocktails",
                         "beverage", "beverages"), _DRINKS),
    ("problem_pattern", ("menu", "pastry", "pastries", "croissant", "croissants", "donut", "donuts", "doughnut",
                         "doughnuts", "cookie", "cookies", "cake", "pizza", "pasta", "bagel", "bagels", "dessert",
                         "desserts", "restaurant", "restaurants", "fast food"), _PASTRY),
    ("problem_pattern", ("protein", "snack", "snacks", "breakfast", "yogurt", "chicken"), _PLATE),
    ("problem_pattern", ("healthy", "healthier", "healthiest", "nuts", "avocado", "olive oil", "granola", "salad",
                         "salads"), _HEALTHY),
    ("problem_pattern", ("steak", "beef", "burger", "burgers"), _MEAT),
    ("problem_pattern", ("chocolate", "candy", "sweets", "treat", "treats", "snacking"), _PLEASURE),
    ("problem_pattern", ("diet", "dieting", "fasting"), _SLIP),
]

STANDING_FACTS: list[tuple[str, str, str]] = [
    (kind, term, lesson) for kind, terms, lesson in _GROUPS for term in terms
]

# --------------------------------------------------------------------------- lanes A and C

# (key, title, url, lesson). Real pages on foods and nutrition for "Tasty enough, not too
# tasty". Each answered on 17-Dec-2026, and every lesson says only what the page's own
# summary says. Never a page about a disease, a drug, an eating disorder or a body.
PAGES: list[tuple[str, str, str, str]] = [
    ("protein", "Protein, a fuel and a building block",
     "https://en.wikipedia.org/wiki/Protein_(nutrition)",
     "Proteins are essential nutrients: they are part of the body's tissue and also a fuel, with the same energy density as carbohydrates."),
    ("thermic-effect", "The energy it takes to digest food",
     "https://en.wikipedia.org/wiki/Specific_dynamic_action",
     "The thermic effect of food is the energy the body spends above its resting rate to process food for use and storage; a common estimate is about 10% of the calories eaten."),
    ("satiety", "Satiety, the full feeling that lasts",
     "https://en.wikipedia.org/wiki/Satiety",
     "Satiety is the feeling of fullness that lasts after a meal until the next one: while food is in the gut, satiety signals overrule hunger signals, then slowly fade as hunger returns."),
    ("satiety-value", "How full a food keeps you, per calorie",
     "https://en.wikipedia.org/wiki/Satiety_value",
     "Satiety value is how much a food makes a person feel full per calorie; the Satiety Index was developed by the Australian researcher Susanna Holt."),
    ("calorie", "What a calorie is",
     "https://en.wikipedia.org/wiki/Calorie",
     "A large calorie, also called a kilocalorie, is the heat needed to raise the temperature of a kilogram of water by one degree Celsius."),
    ("fat-nine-calories", "Fat has nine calories a gram",
     "https://en.wikipedia.org/wiki/Low-fat_diet",
     "Fat provides nine calories per gram, while carbohydrates and protein each provide four calories per gram."),
    ("olive-oil", "Olive oil",
     "https://en.wikipedia.org/wiki/Olive_oil",
     "Olive oil is a vegetable oil made by pressing whole olives and extracting the oil."),
    ("cooking-spray", "Cooking spray, the thin layer",
     "https://en.wikipedia.org/wiki/Cooking_spray",
     "Most cooking sprays have less food energy per serving than poured vegetable oil because they go on in a much thinner layer, and US rules let many be labeled zero-calorie."),
    ("avocado", "The avocado, an unusually oily fruit",
     "https://en.wikipedia.org/wiki/Avocado",
     "The avocado was prized for its large and unusually oily fruit; it is native to the Americas, from Mexico to Peru."),
    ("tahini", "Tahini",
     "https://en.wikipedia.org/wiki/Tahini",
     "Tahini is a Middle Eastern condiment made from ground sesame seeds, served on its own, as a salad dressing, or in hummus, baba ghanoush and halva."),
    ("hummus", "Hummus",
     "https://en.wikipedia.org/wiki/Hummus",
     "Hummus is a Levantine dip of cooked, mashed chickpeas blended with tahini, lemon juice and garlic, usually garnished with olive oil."),
    ("peanut-butter", "Peanut butter",
     "https://en.wikipedia.org/wiki/Peanut_butter",
     "Peanut butter is a spread of ground, dry-roasted peanuts, often with salt, sweeteners or emulsifiers added; it is the most used of the nut butters."),
    ("chicken", "Chicken, the world's second meat",
     "https://en.wikipedia.org/wiki/Chicken_as_food",
     "Chicken is the most common type of poultry and the second most eaten meat in the world, after pork."),
    ("turkey", "Turkey meat",
     "https://en.wikipedia.org/wiki/Turkey_as_food",
     "Turkey meat is a popular poultry dish, especially in North America and the United Kingdom, where it is eaten at Thanksgiving and Christmas and in everyday cooking."),
    ("salmon", "Salmon, an oily fish",
     "https://en.wikipedia.org/wiki/Salmon_as_food",
     "Salmon is an oily fish with a rich content of protein and omega-3 fatty acids."),
    ("egg-white", "The egg white",
     "https://en.wikipedia.org/wiki/Egg_white",
     "Egg white is about 90% water and 10% protein; unlike the yolk, which is high in fat, it has almost no fat and less than 1% carbohydrate."),
    ("cottage-cheese", "Cottage cheese",
     "https://en.wikipedia.org/wiki/Cottage_cheese",
     "Cottage cheese is a fresh cheese made from skimmed milk, hence its low milkfat: an acid separates the milk proteins, the curds, from the whey."),
    ("greek-yogurt", "Greek yogurt, strained",
     "https://en.wikipedia.org/wiki/Strained_yogurt",
     "Greek yogurt is yogurt strained to remove most of its whey, which makes it thicker; in Europe and North America it is often made from low-fat or fat-free milk."),
    ("skyr", "Skyr",
     "https://en.wikipedia.org/wiki/Skyr",
     "Skyr is a traditional Icelandic cultured dairy product with the thickness of strained yogurt and a milder flavor."),
    ("quark", "Quark",
     "https://en.wikipedia.org/wiki/Quark_(dairy_product)",
     "Quark is a soft, white, unaged fresh dairy product made by souring milk and straining it, usually with no salt added."),
    ("tofu", "Tofu",
     "https://en.wikipedia.org/wiki/Tofu",
     "Tofu is made by pressing the curds of soy milk into white blocks: silken, soft, firm and extra firm."),
    ("edamame", "Edamame",
     "https://en.wikipedia.org/wiki/Edamame",
     "Edamame are immature soybeans in their pods, boiled or steamed and often served with salt."),
    ("diet-food", "Diet food, the same food made lighter",
     "https://en.wikipedia.org/wiki/Diet_food",
     "Diet food is any food or drink whose recipe is changed to cut fat, carbohydrates or sugar, so it can be part of a weight-loss diet."),
    ("mayonnaise", "Mayonnaise",
     "https://en.wikipedia.org/wiki/Mayonnaise",
     "Mayonnaise is a thick, creamy sauce used on sandwiches, burgers, bound salads and fries, and it is the base of tartar sauce and ranch dressing."),
    ("vinaigrette", "Vinaigrette, oil plus acid",
     "https://en.wikipedia.org/wiki/Vinaigrette",
     "Vinaigrette is a dressing made by mixing an edible oil with a mild acid such as vinegar or lemon juice."),
    ("butter", "Butter",
     "https://en.wikipedia.org/wiki/Butter",
     "Butter is made from the fat and protein of churned cream and is about 81% butterfat."),
    ("coconut-oil", "Coconut oil",
     "https://en.wikipedia.org/wiki/Coconut_oil",
     "Coconut oil is an edible oil from the meat of the coconut; it is a white solid fat below about 25 degrees Celsius (77 Fahrenheit)."),
    ("pita", "Pita",
     "https://en.wikipedia.org/wiki/Pita",
     "Pita is a family of round, yeast-leavened wheat flatbreads common around the Mediterranean and the Middle East, the best known with a pocket inside."),
    ("shirataki", "Shirataki noodles",
     "https://en.wikipedia.org/wiki/Shirataki_noodles",
     "Shirataki are translucent Japanese noodles made from the konjac plant: chewy, with little flavor before seasoning."),
    ("air-fryer", "The air fryer is a small convection oven",
     "https://en.wikipedia.org/wiki/Convection_oven",
     "A convection oven uses fans to move hot air around the food, and small countertop convection ovens for the home are often sold as air fryers."),
    ("deep-frying", "Deep frying",
     "https://en.wikipedia.org/wiki/Deep_frying",
     "Deep frying cooks food submerged in hot fat, today most commonly oil."),
    ("popcorn", "Popcorn",
     "https://en.wikipedia.org/wiki/Popcorn",
     "Popcorn is a corn kernel that puffs up when heated, one of the oldest snacks, eaten salted, buttered, sweetened or with flavorings."),
    ("sugar-substitute", "Sugar substitutes",
     "https://en.wikipedia.org/wiki/Sugar_substitute",
     "A sugar substitute gives a sweetness like sugar with much less food energy, which makes it a zero-calorie or low-calorie sweetener."),
    ("diet-soda", "Diet soda",
     "https://en.wikipedia.org/wiki/Diet_soda",
     "Diet soft drinks contain little or no sugar or calories; they were first sold in 1949."),
    ("granola", "Granola",
     "https://en.wikipedia.org/wiki/Granola",
     "Granola is rolled oats, nuts, seeds and honey, usually baked with oil until crisp, and dried fruit or chocolate are often added."),
    ("dried-fruit", "Dried fruit",
     "https://en.wikipedia.org/wiki/Dried_fruit",
     "Dried fruit has most of its water removed, and it is valued for its sweet taste and long shelf life."),
    ("trail-mix", "Trail mix",
     "https://en.wikipedia.org/wiki/Trail_mix",
     "Trail mix is a snack of granola, dried fruit, nuts and sometimes candy, made to take along on hikes for quick energy."),
    ("honey", "Honey is sugar the bees made",
     "https://en.wikipedia.org/wiki/Honey",
     "Bees make honey by gathering the sugary secretions of plants and evaporating the water until the sugars are thick and viscous."),
    ("agave-syrup", "Agave syrup",
     "https://en.wikipedia.org/wiki/Agave_syrup",
     "Agave syrup is a sweetener made from agave plants; blue agave syrup is 56% fructose and 12% glucose."),
    ("dietary-fiber", "Dietary fiber",
     "https://en.wikipedia.org/wiki/Dietary_fiber",
     "Dietary fiber is the part of plant food that digestive enzymes cannot fully break down; it is in legumes, whole grains, vegetables, fruits, nuts and seeds."),
    ("serving-size", "The serving size",
     "https://en.wikipedia.org/wiki/Serving_size",
     "A serving size, or portion size, is the amount of a food or drink that is generally served."),
    ("nutrition-label", "The nutrition facts label",
     "https://en.wikipedia.org/wiki/Nutrition_facts_label",
     "The nutrition facts label is required on most packaged food in many countries and shows what nutrients and other ingredients are in the food."),
]

# "Consistency, not perfection" SEEDS: questions he answers from his own life and his work
# as a coach, never events. Four start from his own opening lines on his pillar page.
# Never a client's name, weight or health details; "people" and "someone", never a client.
STORY_SEEDS: list[tuple[str, str]] = [
    ("chocolate-every-day", "I give every client up to 250 calories a day for chocolate. Why do you do that, and what changes for people who get it?"),
    ("after-the-pizza", "You ate the pizza. Now what? What do you tell people the morning after, and why never a fast?"),
    ("chicken-breast-question", "Hungry, habit or emotion? When did you first ask yourself the chicken breast question, and what did it tell you?"),
    ("photo-you-dont-send", "The photo people least want to send you is the one that helps the most. Why is that?"),
    ("the-time-it-stuck", "You lost 68 kilos and have kept it off for almost 16 years. What was different the time it finally stuck?"),
    ("every-diet-before", "Before your own method you tried keto, paleo, Atkins and low carb. What did each rebound teach you?"),
    ("i-ruined-it", "What do you say to someone who tells you, I already ruined the whole week?"),
    ("good-and-bad-food", "When did you stop calling food good or bad, and what changed when you did?"),
    ("night-fridge", "What does the open fridge at night look like from the inside, and what do you do instead?"),
    ("one-change-a-week", "Why one change a week, and not everything at once on Monday?"),
    ("too-fast", "Why do you slow people down when the weight comes off too fast?"),
    ("willpower", "What did you believe about willpower back then, and what do you believe now?"),
    ("the-party", "What does a wedding or a big party look like for you now, plate by plate?"),
    ("holiday-week", "How do you get through a holiday week without dieting and without giving up?"),
    ("first-week-photos", "What happens in the first week, when people only photograph what they eat and change nothing?"),
    ("the-hardest-habit", "Which habit took you the longest to build, and how did you keep it on the days you did not feel like it?"),
    ("still-consistent", "Almost 16 years later, what keeps you consistent on the days you do not feel like it?"),
    ("your-daily-pleasure", "What is your own daily pleasure today, and how do you fit it in?"),
    ("whole-week-off", "What do you tell someone who stepped off the plan for a whole week?"),
    ("the-number-in-the-morning", "What do you say to someone who weighs in every morning and lets the number decide the day?"),
    ("stress-and-food", "When stress hits, what do you reach for now, and what did you reach for before?"),
    ("nothing-forbidden", "Why is nothing forbidden in your method, not even pastries?"),
]

# --------------------------------------------------------------------------- building


def lane_items() -> list:
    from tce.editorial.lane_seeds import LaneItem

    items = [
        LaneItem(
            kind="curated_clip",
            key=key,
            title=title,
            lesson=lesson,
            url=url,
            language="en",
            meta={"food_page": True, "site": "wikipedia.org"},
        )
        for key, title, url, lesson in PAGES
    ]
    items += [
        LaneItem(
            kind="story_seed",
            key=key,
            title=question[:120],
            lesson=question,
            language="en",
            meta={"seed": True, "he_fills_in": True},
        )
        for key, question in STORY_SEEDS
    ]
    return items


def standing_facts() -> list:
    from tce.news.standing import StandingFact

    return [StandingFact(anchor_kind=k, anchor_term=t, lesson=lesson) for k, t, lesson in STANDING_FACTS]


def validate_all() -> None:
    from tce.editorial.lane_profile import weight_ads_hit
    from tce.news.feeds import is_blocked_host

    for name, url, _k, _t, _v in FEEDS:
        if is_blocked_host(url):
            raise SystemExit(f"refusing a blocked host: {name} ({url})")
    for _key, _title, url, _lesson in PAGES:
        if urlsplit(url).hostname != PAGE_HOST:
            raise SystemExit(f"a page must be a real reference page: {url}")
    for item in lane_items():
        item.validate()
        hit = weight_ads_hit(f"{item.title} {item.lesson}")
        if hit:
            raise SystemExit(f"breaks the weight-loss ad rules: {item.key} ({hit.group(0)})")
    for fact in standing_facts():
        fact.validate()
    if not STRATEGY_MD.startswith("<!-- tce-strategy: replace -->"):
        raise SystemExit("the strategy must replace the owner strategy file")


def print_plan(ws: str) -> None:
    print(f"workspace {ws}")
    print("\n[workspace_strategies] 1 row, replaces the owner strategy file "
          f"({len(STRATEGY_MD)} chars, English)")
    print(f"\n[news_feeds] {len(FEEDS)} feeds (lane B, hidden_calories)")
    for name, url, kind, tier, _v in FEEDS:
        print(f"  [{tier}] {name}  {url}  ({kind})")
    print(f"\n[standing facts] {len(STANDING_FACTS)} (lane B anchors)")
    for kind, term, lesson in STANDING_FACTS:
        print(f"  {kind:16} {term:24} {lesson[:90]}")
    print(f"\n[curated_clip] {len(PAGES)} food and nutrition pages (lane A, tasty_enough)")
    for _key, title, url, _lesson in PAGES:
        print(f"  {title}  {url}")
    print(f"\n[story_seed] {len(STORY_SEEDS)} prompts (lane C, consistency)")
    for key, question in STORY_SEEDS:
        print(f"  {key:26} {question}")
    print(f"\n[editorial_settings] videos_per_week -> {VIDEOS_PER_WEEK}")


def print_live_steps(ws: str) -> None:
    print("\nAfter --apply, create the schedules through the API (not SQL), as ziv on the VPS:")
    for name, cadence, weekday, at, final in (
        ("weekly-content", "weekly", WEEKLY_WEEKDAY, "07:30", "drafting"),
        ("daily-evidence", "daily", 0, "07:15", "extracting"),
    ):
        body = (
            f'{{"enabled":true,"cadence":"{cadence}","weekday":{weekday},"local_time":"{at}",'
            f'"timezone":"{TIMEZONE}","catchup_days":2,"final_stage":"{final}","window_days":7}}'
        )
        print(
            f"  curl -s -X PUT http://127.0.0.1:8200/api/v1/content-runs/schedule/{name} "
            f'-H "Authorization: Bearer $TCE_PRIVATE_ACCESS_KEY" -H "X-Workspace-Id: {ws}" '
            f"-H 'Content-Type: application/json' -d '{body}'"
        )
    print(f"  PYTHONPATH=src python3 scripts/build_anchor_index.py --workspace {ws} --dry-run")


# --------------------------------------------------------------------------- network


async def check_network() -> int:
    import httpx

    from tce.news.feeds import parse_feed

    bad = 0
    async with httpx.AsyncClient(
        timeout=20.0, follow_redirects=True, headers={"user-agent": "tce-news/1.0"}
    ) as client:
        for name, url, kind, tier, _v in FEEDS:
            try:
                r = await client.get(url)
                items = parse_feed(kind, r.text) if r.status_code < 400 else []
            except Exception as exc:  # noqa: BLE001 - report every failure, keep going
                print(f"  FAIL  feed {name}: {type(exc).__name__}")
                bad += 1
                continue
            if r.status_code >= 400 or not items:
                print(f"  FAIL  feed {name}: HTTP {r.status_code}, {len(items)} items")
                bad += 1
                continue
            print(f"  ok    feed [{tier}] {name}: HTTP {r.status_code}, {len(items)} items | "
                  f"{items[0].title[:60]} | {items[0].url[:70]}")
    pages = sorted({url for _key, _title, url, _lesson in PAGES})
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True,
                                 headers={"user-agent": PAGE_USER_AGENT}) as client:
        for url in pages:
            await asyncio.sleep(1.0)  # one page a second (Wikipedia 403s a burst)
            try:
                r = await client.get(url)
            except Exception as exc:  # noqa: BLE001
                print(f"  FAIL  page {url}: {type(exc).__name__}")
                bad += 1
                continue
            if r.status_code != 200:
                print(f"  FAIL  page {url}: HTTP {r.status_code}")
                bad += 1
                continue
            print(f"  ok    page {url}: HTTP {r.status_code}")
    total = len(FEEDS) + len(pages)
    print(f"\n{total - bad}/{total} feeds and pages answered")
    return 1 if bad else 0


# --------------------------------------------------------------------------- sample


def _rotation(key: str, week: str) -> str:
    return hashlib.sha256(f"{week}:{key}".encode()).hexdigest()


async def sample_week(network: bool) -> None:
    """The evidence a coming week would draw on, per lane. Not the model's ideas:
    those need the subscription worker (the live LLM queue), which this never calls."""
    from tce.editorial.common import current_week_start
    from tce.editorial.lane_profile import RESET_COACH

    week = str(current_week_start())[:10]
    print(f"SAMPLE WEEK {week} - evidence offered to the selector, lane by lane")
    print("target mix: " + ", ".join(f"{lane.key} {lane.target}" for lane in RESET_COACH.lanes))
    pages = sorted(PAGES, key=lambda c: _rotation(c[0], week))[: RESET_COACH.reserve_per_lane]
    seeds = sorted(STORY_SEEDS, key=lambda s: _rotation(s[0], week))[: RESET_COACH.reserve_per_lane]
    print(f"\nA tasty_enough - {len(pages)} pages rotated in this week:")
    for _key, title, url, lesson in pages:
        print(f"  {title} {url}\n      {lesson}")
    if network:
        import httpx

        from tce.news.feeds import parse_feed

        terms = [t.lower() for _k, t, _l in STANDING_FACTS]
        found = []
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True,
                                     headers={"user-agent": "tce-news/1.0"}) as client:
            for name, url, kind, _t, _v in FEEDS:
                try:
                    r = await client.get(url)
                    items = parse_feed(kind, r.text)
                except Exception:  # noqa: BLE001
                    continue
                for it in items[:25]:
                    text = f"{it.title} {getattr(it, 'summary', '') or ''}".lower()
                    hits = [t for t in terms if t in text]
                    if hits:
                        found.append((len(hits), name, it.title, hits[:3]))
        found.sort(reverse=True)
        print("\nB hidden_calories - recent feed items that touch his anchors (top 10; the "
              "matcher and the gates decide):")
        for _n, name, title, hits in found[:10]:
            print(f"  [{name}] {title[:90]}  <- {', '.join(hits)}")
    else:
        print("\nB hidden_calories - add --network to read the feeds")
    print(f"\nC consistency - {len(seeds)} prompts rotated in this week:")
    for _key, question in seeds:
        print(f"  {question}")


# --------------------------------------------------------------------------- write


async def apply(ws_text: str) -> None:
    from sqlalchemy import select

    from tce.db.session import async_session
    from tce.editorial import lineup
    from tce.editorial.lane_seeds import seed_lane_items
    from tce.models.news import NewsFeed
    from tce.models.workspace_context import WorkspaceStrategy
    from tce.news.standing import seed_standing_facts

    ws = uuid.UUID(ws_text)
    now = datetime.now(UTC).replace(tzinfo=None)
    async with async_session() as session:
        row = (
            await session.execute(select(WorkspaceStrategy).where(WorkspaceStrategy.workspace_id == ws))
        ).scalar_one_or_none()
        if row is None:
            session.add(WorkspaceStrategy(workspace_id=ws, markdown=STRATEGY_MD,
                                          label="Elad reset coach lanes"))
            print("strategy: written")
        elif row.markdown == STRATEGY_MD:
            print("strategy: unchanged")
        else:
            row.markdown = STRATEGY_MD
            print("strategy: updated")

        existing = {
            f.url: f
            for f in (await session.execute(select(NewsFeed).where(NewsFeed.workspace_id == ws))).scalars()
        }
        added = changed = 0
        for name, url, kind, tier, vendor in FEEDS:
            f = existing.get(url)
            if f is None:
                session.add(NewsFeed(id=uuid.uuid4(), workspace_id=ws, name=name, url=url,
                                     kind=kind, tier=tier, vendor=vendor, enabled=True))
                added += 1
            elif (f.name, f.kind, f.tier, f.vendor) != (name, kind, tier, vendor):
                f.name, f.kind, f.tier, f.vendor = name, kind, tier, vendor
                changed += 1
        print(f"feeds: {added} added, {changed} updated, "
              f"{len(FEEDS) - added - changed} unchanged")
        retired = retire_feeds(existing)
        print(f"retired feeds switched off: {', '.join(retired) if retired else 'none'}")

        facts = await seed_standing_facts(session, ws, standing_facts(), author=AUTHOR, now=now)
        print(f"standing facts: {facts['detail']}")
        counts = await seed_lane_items(session, ws, lane_items(), author=AUTHOR, now=now)
        print(f"pages and prompts: {counts}")
        await session.commit()

        settings_row_count = await lineup.set_videos_per_week(session, ws, VIDEOS_PER_WEEK)
        await session.commit()
        print(f"videos_per_week: {VIDEOS_PER_WEEK} ({settings_row_count})")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--workspace", default=ELAD_WORKSPACE)
    parser.add_argument("--apply", action="store_true", help="write (default is a dry run)")
    parser.add_argument("--dry-run", action="store_true", help="the default; kept explicit")
    parser.add_argument("--check", action="store_true", help="fetch every feed and page")
    parser.add_argument("--sample-week", action="store_true")
    parser.add_argument("--network", action="store_true", help="with --sample-week: read feeds")
    args = parser.parse_args()
    uuid.UUID(args.workspace)
    validate_all()

    if args.check:
        return await check_network()
    if args.sample_week:
        await sample_week(args.network)
        return 0
    print_plan(args.workspace)
    if not args.apply or args.dry_run:
        print("\ndry run: nothing written (pass --apply to write)")
        print_live_steps(args.workspace)
        return 0
    await apply(args.workspace)
    print_live_steps(args.workspace)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
