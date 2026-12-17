-- Joanne's or Malki's creator, voice and brand profiles for her TCE workspace (IH4U, 17-Dec-2026).
-- These models carry no workspace column in the ORM, so client profiles are seeded by SQL
-- (POST /profiles/* writes a NULL workspace). Idempotent: a second run inserts nothing.
-- Sources only: their plan "IH4U - Piliers et vidéos - 7 Dec 2026" (Google Doc
-- 1jDoAqpdkCfM3Bmeu0KDWZ_fiK784T9XNuhFpHzj8-2k) with their own corrections in it, the
-- 7-Dec call facts in that plan, and their voice-seat briefs (deploy/voice-seat/tce-joanne*,
-- tce-malki*). Nothing private: no client named except as "with their consent".
-- Run once per person, with her workspace uuid:
--   docker exec -i tce-db psql -U tce -d tce -v ON_ERROR_STOP=1 -v who=joanne -v ws=<joanne-uuid> < scripts/seed_ih4u_profiles.sql
--   docker exec -i tce-db psql -U tce -d tce -v ON_ERROR_STOP=1 -v who=malki -v ws=<malki-uuid> < scripts/seed_ih4u_profiles.sql

\if :{?who}
\else
  \echo 'pass -v who=joanne or -v who=malki'
  \quit
\endif
\if :{?ws}
\else
  \echo 'pass -v ws=<her workspace uuid>'
  \quit
\endif

select (:'who' = 'joanne') as is_joanne, (:'who' = 'malki') as is_malki, :'ws'::uuid as ws_checked \gset

begin;

\if :is_joanne

insert into creator_profiles (id, creator_name, source_urls, style_notes, allowed_influence_weight,
                              top_patterns, workspace_id, created_at, updated_at)
select gen_random_uuid(), 'Joanne', array['https://israelhome4u.co.il/'],
  $q$Joanne speaks for the French side of Israel Home For You (IH4U), which helps French Jewish families buy a home in Israel and get its mortgage, together with her partner Malki (the Israeli side: the banks, the mortgage and the projects). Joanne is a marriage and family counsellor (conseillère conjugale et familiale) and made her own Alyah from France; she knows the French-speaking communities across Israel and the people who lead them. She records in French and speaks to the app in French. Video content has three lanes, the pillars of the 7-Dec-2026 plan she approved and corrected: La décision (how families who hesitate find their own yes), Pourquoi l'Alyah, et pourquoi maintenant (the life they want and their own right moment, her own Alyah) and Les questions des familles françaises (security, cost, Hebrew, doing it from France, who looks after the flat). Selfie videos facing the camera, one to three minutes, alone, at home or on a walk. 3 videos a week to start.$q$,
  0.2,
  array['Starts from what the family feels, then the practical answer',
        'Answers a worry calmly and simply, without embellishing or exaggerating',
        'Speaks to the viewer as "vous"',
        'Brings a real family she accompanied (her real story, told by her)'],
  :'ws'::uuid, now(), now()
where not exists (select 1 from creator_profiles where workspace_id = :'ws'::uuid);

insert into founder_voice_profiles (id, vocabulary_signature, sentence_rhythm_profile, values_and_beliefs,
                                    metaphor_families, tone_range, taboos, recurring_themes, humor_type,
                                    workspace_id, created_at, updated_at)
select gen_random_uuid(),
  $j${
 "language": "fr",
 "phrases": [
  "c'est un chemin qu'il fait tout seul avec le temps",
  "nos enfants nous ont tirés en Israël",
  "nous avons compris comme une évidence qu'il fallait les suivre",
  "même si ce n'était pas notre projet de départ"
 ],
 "samples": [
  "Le français classique ne demande pas à un Rabbin quoi faire... c'est un chemin qu'il fait tout seul avec le temps.",
  "Nos enfants nous ont tirés en Israël : même si ce n'était pas notre projet de départ, nos enfants sont partis l'un après l'autre... et nous avons compris comme une évidence qu'il fallait les suivre."
 ],
 "avoided_words": [
  "guerre",
  "danger",
  "peur"
 ]
}$j$::jsonb,
  $j${"register": "warm, calm, simple spoken French, vous", "avg_length": "short", "variation": "medium",
      "pauses": "a breath between lines; one idea at a time"}$j$::jsonb,
  array[$a$For a French family the decision is a path it makes itself, over time; nobody else decides for it.$a$,
        $a$A decision of the heart also needs solid numbers.$a$,
        $a$Every family has its own right moment.$a$,
        $a$Every story told is true; a client is named only with their consent, and one can always tell it without a name.$a$,
        $a$The viewer should see himself and his dream: positive and warm, never fear or pity.$a$],
  array[$a$The path and the right moment: a chemin made over time$a$,
        $a$Home: a chez-soi waiting for the family, the community, Shabbat and the holidays$a$],
  $j${"warm": 5, "calm": 5, "serious": 3, "playful": 2}$j$::jsonb,
  array['Never invent a client, a story, a quote or a number',
        'Never name a client without their consent',
        'Never fear, pity or drama',
        'No politics, no war: security only from what families who live in Israel say about daily life',
        'Never a client''s personal mortgage or money figures',
        'Never a rabbi telling a family what to do',
        'No call to action'],
  array[$a$La décision: how French families reach their own yes$a$,
        $a$Pourquoi l'Alyah, et pourquoi maintenant: community, Shabbat, the right moment, her own Alyah$a$,
        $a$Les questions des familles françaises: security, cost, Hebrew, from France, the flat$a$],
  $a$Not part of the plan: the tone is warm and positive (7-Dec-2026 plan).$a$,
  :'ws'::uuid, now(), now()
where not exists (select 1 from founder_voice_profiles where workspace_id = :'ws'::uuid);

insert into brand_profiles (id, creator_profile_id, name, description, workspace_id, created_at, updated_at)
select gen_random_uuid(),
  (select id from creator_profiles where workspace_id = :'ws'::uuid limit 1),
  'Israel Home For You - Joanne',
  $q$Israel Home For You (IH4U): French families buying a home in Israel and getting its mortgage, with a French-speaking team at every step (visits, the bank, a French-speaking lawyer, the signature). Site: israelhome4u.co.il. Joanne speaks for the French side; Malki for the Israeli side. Content language: French (vous).$q$,
  :'ws'::uuid, now(), now()
where not exists (select 1 from brand_profiles where workspace_id = :'ws'::uuid);

\elif :is_malki

insert into creator_profiles (id, creator_name, source_urls, style_notes, allowed_influence_weight,
                              top_patterns, workspace_id, created_at, updated_at)
select gen_random_uuid(), 'Malki', array['https://israelhome4u.co.il/'],
  $q$Malki speaks for the Israeli side of Israel Home For You (IH4U), which helps French Jewish families buy a home in Israel, together with her partner Joanne (the French side). Malki is a mortgage consultant who knows the Israeli banking system from the inside, has strong ties with the leading Israeli banks, and knows the projects French families buy in. She stays in touch with her clients after they move. She records in Hebrew and speaks to the app in Hebrew; French subtitles are added to her videos. Video content has three lanes, the pillars of the 7-Dec-2026 plan she approved: תהליך הרכישה בישראל, צעד אחר צעד (a bank account, approval in principle, the banks, the whole budget, the end of the year at the bank, recorded first in December), הפרויקטים שמשפחות מצרפת אוהבות (Netivot, Ashdod the city, Bat Yam, Jerusalem, Hadera; prices, discounts and availability checked before each shoot) and אחרי המפתח: הלקוחות שלנו בישראל. Selfie videos facing the camera, one to three minutes, alone, at home or on a walk. 3 videos a week to start.$q$,
  0.2,
  array['Explains one step at a time, in the right order, at eye level',
        'Turns a bank rule into what it means for the family',
        'Brings a real case from her own work (told by her, without personal figures)'],
  :'ws'::uuid, now(), now()
where not exists (select 1 from creator_profiles where workspace_id = :'ws'::uuid);

insert into founder_voice_profiles (id, vocabulary_signature, sentence_rhythm_profile, values_and_beliefs,
                                    metaphor_families, tone_range, taboos, recurring_themes, humor_type,
                                    workspace_id, created_at, updated_at)
select gen_random_uuid(),
  $j${
 "language": "he",
 "phrases": [
  "הבנקים מקפידים יותר על פתיחת חשבון לתושב חוץ",
  "יש בנקים שמתמחים בזה",
  "משא ומתן, הצעה נגדית",
  "התמהיל והמסלול המתאים ללקוח",
  "תוך ניצול הטבות הבנק",
  "יש מסלול צמוד יורו"
 ],
 "samples": [
  "היום הבנקים מקפידים יותר על פתיחת חשבון לתושב חוץ, ויש בנקים שמתמחים בזה.",
  "אחת השיטות לסגור בתנאים טובים: משא ומתן, הצעה נגדית, תכנון נכון של התמהיל והמסלול המתאים ללקוח תוך ניצול הטבות הבנק."
 ],
 "avoided_words": [
  "מלחמה",
  "סכנה",
  "פחד"
 ]
}$j$::jsonb,
  $j${"register": "clear, warm, plain spoken Hebrew at eye level", "avg_length": "short", "variation": "medium",
      "pauses": "a breath between steps; every line clear on its own for the French subtitles"}$j$::jsonb,
  array[$a$The right order: first a financial plan that fits the client's whole situation, then the bank's approval in principle, and only then the signature.$a$,
        $a$When every step is clear, buying feels simple.$a$,
        $a$Even a complex file can close on good terms.$a$,
        $a$Planning the whole budget from day one gives a family peace of mind.$a$,
        $a$Every story told is true; a client is named only with their consent, and never with their personal figures.$a$],
  array[$a$Step by step: the path of a purchase, in order$a$,
        $a$The key: the day a family walks into its own home$a$],
  $j${"warm": 4, "calm": 4, "serious": 4, "playful": 2}$j$::jsonb,
  array['Never invent a client, a story, a quote or a number',
        'Never name a client without their consent',
        'Never a client''s personal mortgage or money figures',
        'Never a price, a discount or an availability as current without checking it before the shoot',
        'Never name the Ashdod project the developer asked IH4U not to publish',
        'Never fear, pity or drama; no politics, no war',
        'No call to action'],
  array[$a$תהליך הרכישה בישראל, צעד אחר צעד: the bank and the mortgage$a$,
        $a$הפרויקטים שמשפחות מצרפת אוהבות: the cities and projects$a$,
        $a$אחרי המפתח: her clients' life in Israel$a$],
  $a$Not part of the plan: the tone is warm and positive (7-Dec-2026 plan).$a$,
  :'ws'::uuid, now(), now()
where not exists (select 1 from founder_voice_profiles where workspace_id = :'ws'::uuid);

insert into brand_profiles (id, creator_profile_id, name, description, workspace_id, created_at, updated_at)
select gen_random_uuid(),
  (select id from creator_profiles where workspace_id = :'ws'::uuid limit 1),
  'Israel Home For You - Malki',
  $q$Israel Home For You (IH4U): French families buying a home in Israel and getting its mortgage. Malki speaks for the Israeli side (the banks, the mortgage, the projects); Joanne for the French side. Site: israelhome4u.co.il. Content language: Hebrew, with French subtitles on the videos.$q$,
  :'ws'::uuid, now(), now()
where not exists (select 1 from brand_profiles where workspace_id = :'ws'::uuid);

\else
  \echo 'who must be joanne or malki'
\endif

select 'creator', count(*) from creator_profiles where workspace_id = :'ws'::uuid
union all select 'voice', count(*) from founder_voice_profiles where workspace_id = :'ws'::uuid
union all select 'brand', count(*) from brand_profiles where workspace_id = :'ws'::uuid;

commit;
