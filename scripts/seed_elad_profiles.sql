-- Elad Rosenberg's creator, voice and brand profiles for his TCE workspace (17-Dec-2026).
-- These models carry no workspace column in the ORM, so client profiles are seeded by SQL
-- (POST /profiles/* writes a NULL workspace). Idempotent: a second run inserts nothing.
-- Sources: his 17-Dec-2026 call with Ziv (content in English for American TikTok first,
-- trend videos), his pillar page (his own method and numbers, and the English opening lines
-- written from it; his calls are in Hebrew, so these lines are his voice in English, not a
-- transcript), eladrosenberg.co.il/livui-sicha/ and resetmethod.co.il. Nothing about a
-- client, nothing about money or his programs.
-- Run: docker exec -i tce-db psql -U tce -d tce -v ON_ERROR_STOP=1 < scripts/seed_elad_profiles.sql

begin;

insert into creator_profiles (id, creator_name, source_urls, style_notes, allowed_influence_weight,
                              top_patterns, workspace_id, created_at, updated_at)
select gen_random_uuid(), 'Elad Rosenberg', array['https://eladrosenberg.co.il/livui-sicha/', 'https://resetmethod.co.il/'],
  $q$Elad Rosenberg is an Israeli fitness and nutrition coach (a Wingate graduate, about 15 years in the field) who coaches weight loss and emotional eating with his own Reset Method. He lost 68 kilos (about 150 lbs) himself and has kept it off for almost 16 years, after years of keto, paleo, Atkins and low carb that each ended in hope, restriction and a rebound. He has coached more than 2,000 people one on one: no menu, nothing forbidden, his principles fitted to each person, a pace of half a percent to one percent of body weight a week, tools for emotional eating. Video content is in English for American TikTok first, 5 videos a week, Sunday to Thursday (he keeps Shabbat). Three lanes, his three pillars: Tasty enough, not too tasty (the plate: lean protein on most of it, the diet twin, healthy is not low calorie), The calories you don't see (drinks, pastries, fatty cuts, restaurant portions, food in the news) and Consistency, not perfection (the daily pleasure, a slip is not ruin, hungry or habit or emotion). Trend formats: good / not good, good, better, best, this or that. Each video is 20 to 40 seconds, one idea, one number on the screen.$q$,
  0.2,
  array['Opens on one surprising number about a food everyone eats',
        'Rates foods in front of him: good, better, best',
        'Tells his own struggle in the first person, never points it at the viewer',
        'Gives a rule, then the reason in one plain line'],
  '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0', now(), now()
where not exists (select 1 from creator_profiles where workspace_id = '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0');

insert into founder_voice_profiles (id, vocabulary_signature, sentence_rhythm_profile, values_and_beliefs,
                                    metaphor_families, tone_range, taboos, recurring_themes, humor_type,
                                    workspace_id, created_at, updated_at)
select gen_random_uuid(),
  $j${
 "language": "en",
 "phrases": [
  "consistency, not perfection",
  "tasty enough, not too tasty",
  "the calories you don't see",
  "I call it the twin",
  "it's not forbidden forever, it's just not yet",
  "your next meal, as normal",
  "hungry, habit or emotion?"
 ],
 "samples": [
  "One tablespoon of olive oil is 120 calories. Your healthy salad might have four.",
  "The one rule I give every client: most of your plate is lean protein. Every meal.",
  "Same food, half the calories. I call it the twin.",
  "Healthy does not mean low calorie. Nuts, avocado and tahini prove it.",
  "Fresh squeezed juice still counts. Your body barely notices calories you drink.",
  "Your coffee is not the problem. The milk, the sugar and the syrup are.",
  "I give every client up to 250 calories a day for chocolate. Here is why.",
  "You ate the pizza. Now what? Not a fast. Your next meal, as normal."
 ],
 "avoided_words": [
  "cheat meal",
  "guilty pleasure",
  "junk",
  "clean eating",
  "bad food",
  "overweight",
  "hacks",
  "secret"
 ]
}$j$::jsonb,
  $j${"register": "warm, direct, a little cheeky spoken English", "avg_length": "short", "variation": "low",
      "pauses": "a beat after the number, then the rule"}$j$::jsonb,
  array[$a$Weight loss needs consistency, not perfection.$a$,
        $a$No food is good or bad, and none is forbidden; some are just not yet.$a$,
        $a$Most of the plate is lean protein, every meal.$a$,
        $a$Healthy does not mean low calorie.$a$,
        $a$The calories you drink count, even when the body barely notices them.$a$,
        $a$A daily pleasure of 150 to 250 calories keeps people going without feeling deprived.$a$,
        $a$A slip is not ruin: no fasting to make up for it, the next meal is a normal meal.$a$],
  array[$a$The plate: what goes on it and what it is swapped for$a$,
        $a$The twin: the same food, half the calories$a$,
        $a$Hungry, habit or emotion: the chicken breast question$a$],
  $j${"playful": 3, "serious": 4, "vulnerable": 3, "provocative": 3}$j$::jsonb,
  array['Never invent a story, a client, a quote, a result or a number',
        'Never a client''s name, weight, photo or health details',
        'Never tell the viewer they are overweight or fat, nothing negative about their body',
        'Never a before and after, a scale or a weigh-in shot, or pounds promised by a date',
        'Never weight-loss drugs, diseases, medication or medical claims',
        'Never prices, fees, money, his programs or anything legal',
        'No politics, war, crime or tragedy',
        'No call to action'],
  array[$a$He lost 68 kilos (about 150 lbs) and has kept it off for almost 16 years$a$,
        $a$Tasty enough, not too tasty: the plate$a$,
        $a$The calories you don't see: drinks, pastries, fatty cuts, restaurant portions$a$,
        $a$Consistency, not perfection: the daily pleasure, a slip is not ruin$a$],
  $a$Cheeky and direct about food, gentle about people; laughs at the diets he tried, never at anyone's body.$a$,
  '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0', now(), now()
where not exists (select 1 from founder_voice_profiles where workspace_id = '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0');

insert into brand_profiles (id, creator_profile_id, name, description, workspace_id, created_at, updated_at)
select gen_random_uuid(),
  (select id from creator_profiles where workspace_id = '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0' limit 1),
  'Elad Rosenberg - Reset Method',
  $q$Weight-loss and emotional-eating coach, the Reset Method, Israel. Sites: eladrosenberg.co.il and resetmethod.co.il. Content language: English, for American TikTok first.$q$,
  '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0', now(), now()
where not exists (select 1 from brand_profiles where workspace_id = '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0');

select 'creator', count(*) from creator_profiles where workspace_id = '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0'
union all select 'voice', count(*) from founder_voice_profiles where workspace_id = '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0'
union all select 'brand', count(*) from brand_profiles where workspace_id = '596ad561-0e7f-4cff-aeaf-f3f21c66f5b0';

commit;
