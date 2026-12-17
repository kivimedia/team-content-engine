# ruff: noqa: E501 - the seed data (the approved ideas) reads better unwrapped
"""Seed Joanne's or Malki's three idea lanes (IH4U, Israel Home For You).

Dry run by default: prints every row it would write and writes nothing. Idempotent:
running it twice with --apply writes nothing the second time.

  --who joanne   lane profile `ih4u_joanne`, French ("vous")
                   joanne_decision    La décision
                   joanne_why_alyah   Pourquoi l'Alyah, et pourquoi maintenant
                   joanne_questions   Les questions des familles françaises
  --who malki    lane profile `ih4u_malki`, Hebrew (her videos get French subtitles)
                   malki_buying_steps תהליך הרכישה בישראל, צעד אחר צעד
                   malki_projects     הפרויקטים שמשפחות מצרפת אוהבות
                   malki_after_keys   אחרי המפתח: הלקוחות שלנו בישראל

Every lane is story-led: each of her 15 approved video ideas is one story_seed (what
the video says, then the real-story question she answers from her own work), tagged
with its lane in the source meta. No news lane, no feeds, no standing facts.

Also: the workspace strategy (her language, replaces the owner strategy file) and
videos_per_week 3. Her creator, voice and brand profiles are seeded by SQL
(scripts/seed_ih4u_profiles.sql): those models carry no workspace column.

Source (the only one): the Google Doc "IH4U - עמודי תווך וסרטונים / Piliers et vidéos -
7 Dec 2026" (1jDoAqpdkCfM3Bmeu0KDWZ_fiK784T9XNuhFpHzj8-2k), with their review in it:
- Joanne, pillar 1 idea 1: the rabbi version is out ("le français classique ne demande
  pas à un Rabbin quoi faire... c'est un chemin qu'il fait tout seul avec le temps");
  her own version is in: « Nos enfants nous ont tirés vers Israël ».
- Malki approved all three pillars, with her edits (the bank account, the order of the
  approval in principle, the December idea with negotiation and a euro-indexed track,
  recorded first). Ashdod is the city, never the project the developer asked IH4U not
  to publish. Netanya was only a "?" and is left out. Prices, discounts and
  availability are from 7-Dec and are checked before each shoot.

Usage (on the VPS, from the app directory):
    PYTHONPATH=src python3 scripts/seed_ih4u_lanes.py --who joanne --workspace <uuid>          # dry run
    PYTHONPATH=src python3 scripts/seed_ih4u_lanes.py --who joanne --workspace <uuid> --apply  # write
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import uuid
from datetime import UTC, datetime

AUTHOR = "ih4u-lanes-seed"
VIDEOS_PER_WEEK = 3
TIMEZONE = "Asia/Jerusalem"
PLAN = "IH4U plan 7-Dec-2026"

# --------------------------------------------------------------------------- strategies

STRATEGY_JOANNE = """<!-- tce-strategy: replace -->
# Stratégie de contenu - Joanne, Israel Home For You

## À qui elle parle
Aux familles juives de France qui pensent à leur Alyah ou à acheter un logement en \
Israël : des couples, des parents, des retraités, des familles dont les enfants vivent \
déjà là-bas. Joanne apporte le regard français : conseillère conjugale et familiale, elle \
a fait elle-même son Alyah depuis la France. Malki, son associée, apporte le regard \
israélien (la banque, le prêt, les programmes).

## Trois piliers, 15 sujets (5 par pilier)
3 vidéos par semaine pour commencer : les 15 sujets suffisent pour les cinq premières \
semaines. Des vidéos selfie face caméra, d'une à trois minutes, seule, à la maison ou en \
marchant, en français. Chaque script existe en deux formes : des points clés et un texte \
complet.

1. **La décision** : comment les familles qui hésitent trouvent leur « oui ». Pour un \
Français, la décision est un chemin qu'on fait soi-même, avec le temps (jamais un rabbin \
qui dit quoi faire).
2. **Pourquoi l'Alyah, et pourquoi maintenant** : la vie qu'on souhaite pour soi et sa \
famille, la communauté, le Chabbat et les fêtes, le bon moment de chaque famille, son \
Alyah à elle.
3. **Les questions des familles françaises** : la sécurité, le coût, l'hébreu, tout faire \
depuis la France, qui s'occupe de l'appartement. Des réponses calmes et simples.

Chaque sujet garde une place pour son histoire vraie : « À vous de raconter ».

## Voix
Chaleureuse, calme, simple, positive. Elle vouvoie le spectateur. Des phrases courtes.

## Jamais
- Inventer une histoire, un client, une citation ou un chiffre : toutes les histoires sont \
vraies.
- Nommer un client sans son accord (on peut toujours raconter sans nom).
- Dramatiser, faire peur ou apitoyer.
- La politique ou la guerre. La sécurité se raconte par le quotidien des familles qui vivent \
ici.
- Les chiffres personnels du prêt d'un client.
- Un appel à l'action.
"""

STRATEGY_MALKI = """<!-- tce-strategy: replace -->
# אסטרטגיית תוכן - מלכי, Israel Home For You

## למי היא מדברת
למשפחות יהודיות מצרפת שקונות בית בישראל, לפני העלייה או אחריה. מלכי מדברת מנקודת המבט \
הישראלית: יועצת משכנתאות שמכירה את המערכת הבנקאית בישראל מבפנים ואת הפרויקטים שמשפחות \
מצרפת קונות בהם. ג׳ואן, השותפה שלה, מדברת מנקודת המבט הצרפתית.

## שלושה עמודי תווך, 15 נושאים (5 בכל אחד)
3 סרטונים בשבוע בהתחלה: 15 הנושאים מספיקים לחמשת השבועות הראשונים. סרטוני סלפי מול \
המצלמה, דקה עד שלוש, לבד, בבית או בהליכה, בעברית. לסרטונים שלה מוסיפים כתוביות בצרפתית. \
כל תסריט מגיע בשתי צורות: נקודות קצרות ותסריט מלא.

1. **תהליך הרכישה בישראל, צעד אחר צעד**: חשבון בנק, אישור עקרוני, הבנקים, כל התקציב, \
וסוף השנה בבנק. את סרטון סוף השנה מקליטים ראשון, עוד בדצמבר.
2. **הפרויקטים שמשפחות מצרפת אוהבות**: נתיבות, אשדוד, בת ים, ירושלים, חדרה. לפני כל \
צילום בודקים שהמחירים, ההנחות והזמינות עדיין עדכניים. באשדוד מדברים על העיר, לא על פרויקט \
אחד בה.
3. **אחרי המפתח: הלקוחות שלנו בישראל**: יום המפתח, החודשים הראשונים, המשכנתא אחרי העלייה \
ושנה אחרי.

בכל נושא יש מקום לסיפור האמיתי שלה.

## קול
חם, ברור, בגובה העיניים, חיובי. משפטים קצרים.

## אף פעם
- להמציא סיפור, לקוח, ציטוט או מספר: כל סיפור אמיתי.
- שם של לקוח בלי אישורו (תמיד אפשר לספר בלי שם).
- להפחיד או לעורר רחמים.
- פוליטיקה או מלחמה.
- מספרים אישיים של משכנתא של לקוח.
- מחיר, הנחה או זמינות כאילו הם עדכניים בלי לבדוק לפני הצילום.
- קריאה לפעולה.
"""

# --------------------------------------------------------------------------- the 15 ideas

# (lane, key, title, what the video says, the real-story question). Text from the plan
# as approved and corrected; a client is named only as "with their consent".
Seed = tuple[str, str, str, str, str]

JOANNE: list[Seed] = [
    # Pilier 1 : la décision
    ("joanne_decision", "decision-1-nos-enfants", "« Nos enfants nous ont tirés vers Israël »",
     "Ce n'était pas leur projet de départ : leurs enfants sont partis en Israël l'un après l'autre, et un jour les parents ont compris, comme une évidence, qu'il fallait les suivre. Joanne raconte une famille comme celle-là : comment tout a commencé, à quel moment le « oui » est venu, et ce que c'est aujourd'hui de vivre près de ses enfants et petits-enfants. Le message : pour beaucoup de Français, la décision ne se prend pas en un jour, c'est un chemin qu'on fait soi-même, avec le temps.",
     "Quelle famille avez-vous accompagnée qui est venue en Israël en suivant ses enfants ? À quel moment a-t-elle su que c'était le moment, et que dit-elle aujourd'hui ?"),
    ("joanne_decision", "decision-2-comptable", "Le comptable qui a tout éclairci",
     "Avant de dire oui, beaucoup de familles consultent une personne de confiance, comme un expert-comptable ou un conseiller. Joanne raconte un cas réel. Les questions à se poser avant de décider, et pourquoi une décision de cœur a aussi besoin de chiffres solides.",
     "Lequel de vos clients a consulté un comptable ou un conseiller ? Que lui a-t-il dit, et comment cela l'a-t-il aidé à avancer ?"),
    ("joanne_decision", "decision-3-venir-voir", "« Je ne pouvais pas décider avant d'être venu voir »",
     "Certaines décisions ne se prennent qu'une fois sur place : dans la rue, en entrant dans l'appartement, en sentant le quartier. À quoi ressemble un voyage de découverte en Israël, et ce qu'il faut y voir pour rentrer en France avec une décision.",
     "Parlez-nous d'une famille qui s'est décidée grâce à une visite. À quel moment a-t-elle su ?"),
    ("joanne_decision", "decision-4-l-un-est-pret", "Quand l'un est prêt et l'autre pas encore",
     "Dans beaucoup de couples, l'un rêve d'Israël depuis des années et l'autre a besoin de plus de temps. Joanne, conseillère conjugale et familiale, raconte comment les couples arrivent à un « oui » commun, au rythme des deux.",
     "Un couple que vous avez accompagné, où l'un était prêt avant l'autre, sans noms si vous préférez. Qu'est-ce qui les a aidés à se retrouver ?"),
    ("joanne_decision", "decision-5-changer-de-cap", "On a le droit de changer de cap en chemin",
     "Parfois, après des mois de recherches, on comprend que le bon projet est ailleurs. Changer de plan n'est pas un échec, c'est une étape vers une bonne décision. Par exemple Laurent et Sarah (à nommer seulement avec leur accord), qui ont complètement changé de projet et ont trouvé à Ashdod un chez-soi qui leur correspond beaucoup mieux.",
     "Qu'est-ce qui a fait comprendre à Laurent et Sarah (ou à une autre famille) qu'il fallait changer de cap ? Et comment vivent-ils leur choix aujourd'hui ?"),
    # Pilier 2 : pourquoi les Français font leur Alyah, et pourquoi maintenant
    ("joanne_why_alyah", "alyah-1-communaute", "Là où les familles françaises se sentent chez elles",
     "Joanne connaît les communautés francophones partout dans le pays, et ceux qui les animent. Elle raconte ce qu'une communauté apporte à une famille qui arrive : une synagogue où l'on parle français, des voisins qui parlent la même langue, des amis pour les enfants.",
     "Dans quelle communauté s'est installée la dernière famille que vous avez accompagnée, et qu'est-ce qui a fait pencher la balance ?"),
    ("joanne_why_alyah", "alyah-2-premier-chabbat", "Le premier Chabbat dans la nouvelle maison",
     "En Israël, le Chabbat et les fêtes donnent le rythme à toute la rue, pas seulement à la maison : les hanoukkiot allumées aux fenêtres de tout le quartier, la ville qui ralentit le vendredi après-midi. Joanne raconte ce que les familles ressentent lors de leurs premières fêtes ici.",
     "Qu'est-ce qu'une famille vous a dit après son premier Chabbat ou sa première fête en Israël ?"),
    ("joanne_why_alyah", "alyah-3-le-bon-moment", "Pourquoi maintenant : le bon moment pour la famille",
     "Chaque famille a son propre « maintenant » : des enfants qui vont bientôt entrer à l'école, des enfants déjà installés en Israël, une retraite qui approche. Joanne raconte comment les familles reconnaissent leur moment et construisent leur projet autour.",
     "Quelle famille a organisé son installation autour d'un moment précis, comme la rentrée scolaire des enfants ? Comment cela s'est-il passé concrètement ?"),
    ("joanne_why_alyah", "alyah-4-acheter-avant", "Acheter maintenant, s'installer plus tard",
     "Beaucoup de familles achètent en Israël avant d'être prêtes à partir : pour investir, pour les enfants, ou pour avoir un chez-soi qui les attend le jour de leur Alyah. Joanne explique comment cela fonctionne et pourquoi cela apporte de la sérénité.",
     "Parlez-nous d'une famille qui a acheté avant de s'installer. Qu'est-ce que ça a changé pour elle de savoir qu'un chez-soi l'attendait ?"),
    ("joanne_why_alyah", "alyah-5-mon-alyah", "Mon Alyah",
     "Joanne a elle-même fait son Alyah depuis la France. Elle raconte le moment où elle a su que c'était le bon moment, et ce qu'elle apporte de son propre parcours à chaque famille qu'elle accompagne.",
     "Quel moment de votre Alyah vous a le plus marquée ? Et qu'est-ce qui vous a convaincue ?"),
    # Pilier 3 : les questions que me posent les familles françaises, et les réponses
    ("joanne_questions", "questions-1-securite", "On me pose la question de la sécurité. Voici ce que racontent mes clients",
     "C'est la question que Joanne entend le plus souvent, et elle y répond simplement : à quoi ressemble le quotidien des familles qui vivent déjà ici, et ce qu'elles racontent de leur vie en Israël au bout d'un an. Sans enjoliver ni exagérer.",
     "Qu'est-ce qu'une famille installée ici vous a dit de son ressenti au quotidien ?"),
    ("joanne_questions", "questions-2-trop-cher", "« Ce n'est pas trop cher pour nous ? »",
     "Beaucoup de familles sont persuadées d'avance que ce n'est pas à leur portée, et découvrent qu'il existe des possibilités dans plusieurs villes et pour plusieurs budgets. Joanne explique comment on le vérifie en un seul échange, avec Malki, avant de renoncer au rêve.",
     "Une famille qui pensait que c'était hors de portée, et qui a découvert que c'était possible. Qu'a-t-elle découvert ?"),
    ("joanne_questions", "questions-3-pas-hebreu", "« Je ne parle pas hébreu »",
     "On peut acheter en Israël sans parler hébreu, quand on a à ses côtés une équipe qui parle français à chaque étape : les visites, la banque, un avocat francophone, la signature. Joanne parle des documents et des questions auxquels elle fait toujours attention, pour qu'aucune famille ne passe à côté.",
     "Le jeune couple d'olim (L.N., à nommer seulement avec son accord) a écrit que vous lui aviez fait découvrir des documents dont il ignorait l'existence. Quels documents, quelles questions à poser au propriétaire, et pourquoi était-ce important ?"),
    ("joanne_questions", "questions-4-depuis-la-france", "« Peut-on tout faire depuis la France ? »",
     "Tout le parcours peut commencer depuis chez soi, en France, en visioconférence, puis continuer en Israël à l'arrivée. Joanne explique ce qui se fait à distance et ce qu'il vaut mieux faire sur place.",
     "Une famille qui a commencé avec vous depuis la France, en visio. À quoi ont ressemblé les premières semaines, et quand est-elle venue visiter ?"),
    ("joanne_questions", "questions-5-l-appartement", "« Qui s'occupe de l'appartement quand nous sommes en France ? »",
     "Même après la remise des clés, on n'est pas seul : location, recherche de locataires, entretien et travaux, avec des professionnels en qui Joanne a confiance. Ainsi l'appartement travaille pour vous, même de loin.",
     "Un client dont l'appartement est loué ou entretenu par votre intermédiaire pendant qu'il est en France. Comment cela se passe-t-il pour lui ?"),
]

MALKI: list[Seed] = [
    # עמוד תווך 1: תהליך הרכישה בישראל, צעד אחר צעד
    ("malki_buying_steps", "steps-1-bank-account", "פותחים חשבון בנק בישראל: מה להביא",
     "אחד הצעדים שכדאי לעשות מוקדם הוא פתיחת חשבון בנק בישראל. היום הבנקים מקפידים יותר על פתיחת חשבון לתושב חוץ, ויש בנקים שמתמחים בזה. מלכי מסבירה לאיזה בנק כדאי לפנות, עוברת על המסמכים שצריך להביא מצרפת, ואיך מתכוננים כדי שהכול יתקדם מהר.",
     "איזה מסמך משפחות שוכחות להביא הכי הרבה? יש מקרה שזכור לך במיוחד?"),
    ("malki_buying_steps", "steps-2-approval-in-principle", "אישור עקרוני: לדעת את התקציב לפני שמתאהבים בדירה",
     "הסדר הנכון: קודם בונים תכנון פיננסי שמתאים למצב הכולל של הלקוח, אחר כך מגישים לבנק כדי לקבל אישור עקרוני על היכולת הפיננסית, ורק אז חותמים על רכישת הדירה. מלכי מסבירה מה זה אישור עקרוני למשכנתא, למה כדאי לקבל אותו עוד לפני הביקורים, ואיך הוא נותן למשפחה לבחור בביטחון.",
     "משפחה שהגיעה לביקורים עם אישור עקרוני ביד. מה זה שינה להם?"),
    ("malki_buying_steps", "steps-3-the-banks", "איך אני מנהלת בשבילכם את המשא ומתן מול הבנקים",
     "למלכי יש קשרים חזקים עם הבנקים המובילים בישראל. היא מספרת מה הבנק בודק בתיק של קונה מצרפת, איך משווים בין הצעות, ולמה גם תיק מורכב אפשר לסגור בתנאים טובים.",
     "ספרי על תיק מורכב שהצלחת לסגור בתנאים טובים, בלי שמות ובלי מספרים אישיים אם הלקוח מעדיף. מה עשה את ההבדל?"),
    ("malki_buying_steps", "steps-4-whole-budget", "כל התקציב מהיום הראשון",
     "מעבר למחיר הדירה יש עוד כמה הוצאות: עורך דין, מס רכישה, דמי תיווך ועוד. מלכי מסבירה איך מכניסים את כולן לתוכנית כבר מההתחלה, ומה ההטבה שעולים חדשים מקבלים במס הרכישה.",
     "משפחה שתכננה איתך את כל ההוצאות מראש. איך הם הרגישו ביום החתימה?"),
    ("malki_buying_steps", "steps-5-december-at-the-bank", "סוף השנה בבנק: למה כדאי לנצל את דצמבר",
     "לקראת סוף השנה האזרחית כל בנק רוצה לדווח על כמה שיותר עסקאות, ולכן הבנקים פתוחים יותר לסגור תיקים עכשיו. מלכי מסבירה מה זה אומר למשפחה שמתכננת לקנות, מה אפשר להתחיל כבר החודש כדי ליהנות מזה, ואיך סוגרים בתנאים טובים: משא ומתן, הצעה נגדית, ותכנון נכון של התמהיל והמסלול שמתאים ללקוח תוך ניצול הטבות הבנק (יש גם מסלול צמוד יורו). את הסרטון הזה מקליטים ראשון, עוד בדצמבר.",
     "מה כתבו לך מנהלי הבנקים בשבועות האחרונים? יש לקוח שכבר נהנה מזה?"),
    # עמוד תווך 2: הפרויקטים שמשפחות מצרפת אוהבות (לפני כל צילום: לבדוק שהמחירים, ההנחות והזמינות עדכניים)
    ("malki_projects", "projects-1-netivot-up-life", "נתיבות, UP LIFE: קהילה צרפתית שכבר מחכה לכם",
     "במערב נתיבות יש קהילה צרפתית מפותחת ובית כנסת צרפתי, ודירות החל מ-1.3 מיליון ₪ (מחיר מ-7 בדצמבר 2026: לבדוק לפני הצילום). מלכי מספרת למי הפרויקט מתאים ולמה משפחות מצרפת מרגישות שם בבית מהיום הראשון.",
     "שירלי, עולה חדשה מצרפת שגרה בנתיבות (רק באישורה), או משפחה אחרת שבחרה בנתיבות: מה הם אמרו כשראו את השכונה?"),
    ("malki_projects", "projects-2-ashdod", "אשדוד: העיר שהצרפתים אוהבים",
     "מלכי מספרת למה אשדוד אהובה כל כך על משפחות מצרפת, ואילו פרויקטים בעיר מתאימים להן היום. מדברים על העיר, לא על פרויקט אחד בה.",
     "מה מספרות לך משפחות מצרפת שקנו באשדוד על החיים בעיר?"),
    ("malki_projects", "projects-3-bat-yam-hagiborim", "בת ים, הגיבורים: על הגבול של תל אביב",
     "על גבול תל אביב, עם הארנונה של בת ים, 10 דקות הליכה מהים, באזור בהתחדשות עירונית (לבדוק לפני הצילום שהזמינות עדכנית). מלכי מסבירה למי זה מתאים: למי שרוצה את תל אביב קרובה, ואת הים עוד יותר קרוב.",
     "למי הצגת את הפרויקט הזה, ומה תפס אותם?"),
    ("malki_projects", "projects-4-jerusalem-holyland-vision", "ירושלים: שתי דרכים לגור בעיר (הולילנד ו-VISION)",
     "הולילנד ברמת שרת: שלושה מגדלים, נוף עוצר נשימה של ירושלים ואכלוס בקרוב. VISION בתלפיות: שני מגדלים ובניין בוטיק, באזור עם פוטנציאל לעליית ערך, עם הנחה של 500 אלף ₪ (הנחה מ-7 בדצמבר 2026: לבדוק לפני הצילום). מלכי משווה בין השניים ועוזרת לצופה להבין מה מתאים לו.",
     "ספרי על משפחה שבחרה באחד מהשניים. מה משפחות מצרפת מחפשות כשהן אומרות \"ירושלים\"?"),
    ("malki_projects", "projects-5-hadera-ocean-54", "חדרה, OCEAN 54: לגור מול הים",
     "שכונה חדשה על הים, בניין בוטיק בן 10 קומות עם 3 מעליות ונוף עוצר נשימה (לבדוק לפני הצילום שהזמינות עדכנית). מלכי מספרת למי הפרויקט מתאים ואיך נראה היום יום בשכונה חדשה על חוף הים.",
     "מה הלקוחות אומרים כשהם רואים את הנוף בפעם הראשונה? יש משפחה שזכורה לך?"),
    # עמוד תווך 3: אחרי המפתח: הלקוחות שלנו בישראל
    ("malki_after_keys", "after-1-key-day", "יום המפתח",
     "הרגע שבו משפחה מקבלת את המפתח ונכנסת לבית שלה בפעם הראשונה. מלכי מספרת על אחד הרגעים האלה, ומה הוא אומר על כל הדרך שקדמה לו.",
     "אם היית באחד מימי המפתח, מה המשפחה עשתה או אמרה כשנכנסה?"),
    ("malki_after_keys", "after-2-first-months", "החודשים הראשונים בארץ",
     "אולפן, בית ספר לילדים, שכנים חדשים, הקניות הראשונות. איך משפחה מצרפת מוצאת את הקצב שלה, ומה עוזר לה להרגיש בבית מהר.",
     "מה סיפרה לך משפחה על החודשים הראשונים שלה? מה הפתיע אותם לטובה?"),
    ("malki_after_keys", "after-3-corine-and-claude", "קורין וקלוד, בלב ירושלים",
     "זוג שקנה דירה בלב ירושלים, אף שרכישה בירושלים בלי לשלוט בשפה ובלי להכיר את השוק נראתה להם אתגר אמיתי. מה הם מספרים היום על הדירה בירושלים. השמות שלהם רק באישורם.",
     "את בקשר עם קורין וקלוד? מה הם מספרים היום על הדירה בירושלים, ואם הם כבר גרים שם, על החיים בעיר?"),
    ("malki_after_keys", "after-4-mortgage-after-alyah", "אחרי העלייה: להתאים את המשכנתא לחיים החדשים",
     "כשמשפחה עולה, הרבה דברים משתנים: העבודה, ההכנסה, ולפעמים גם המטבע. מלכי מסבירה מה כדאי לבדוק במשכנתא ברגע הזה, ואיך אפשר להתאים את התוכנית לחיים החדשים בישראל.",
     "יש משפחה שליווית לפני העלייה וגם אחריה, בלי מספרים אישיים אם היא מעדיפה? מה השתנה אצלה במשכנתא, ואיך עזרת לה להתאים את התוכנית?"),
    ("malki_after_keys", "after-5-a-year-later", "שנה אחרי: המשכנתא בחיים האמיתיים",
     "מלכי חוזרת למשפחה שנה אחרי החתימה: איך ההחזר החודשי שתכננו יחד משתלב היום בחיים שלהם, ולמה תכנון נכון מראש נותן שקט.",
     "יש לקוח שדיברת איתו שנה אחרי, בלי מספרים אישיים אם הוא מעדיף? מה הוא אמר לך על המשכנתא היום?"),
]

WHO: dict[str, dict] = {
    "joanne": {"profile": "ih4u_joanne", "language": "fr", "seeds": JOANNE,
               "strategy": STRATEGY_JOANNE, "label": "Joanne IH4U lanes"},
    "malki": {"profile": "ih4u_malki", "language": "he", "seeds": MALKI,
              "strategy": STRATEGY_MALKI, "label": "Malki IH4U lanes"},
}

# --------------------------------------------------------------------------- building


def _profile(who: str):
    from tce.editorial.lane_profile import PROFILES

    return PROFILES[WHO[who]["profile"]]


def lane_items(who: str) -> list:
    from tce.editorial.lane_seeds import LaneItem

    language = WHO[who]["language"]
    items = []
    for lane, key, title, says, question in WHO[who]["seeds"]:
        meta = {"seed": True, "she_fills_in": True, "lane": lane, "plan": PLAN}
        if lane == "malki_projects":
            meta["check_before_shoot"] = "prices, discounts and availability"
        if key == "steps-5-december-at-the-bank":
            meta["record_first"] = "December 2026"
        items.append(LaneItem(kind="story_seed", key=key, title=title[:120],
                              lesson=f"{says} {question}", language=language, meta=meta))
    return items


def validate_all(who: str) -> None:
    from tce.editorial.lane_profile import never_said

    profile = _profile(who)
    seeds = WHO[who]["seeds"]
    per_lane = {key: 0 for key in profile.lane_keys}
    for lane, _key, _title, _says, question in seeds:
        if lane not in per_lane:
            raise SystemExit(f"{lane}: not a lane of {profile.name}")
        per_lane[lane] += 1
        if not question.rstrip().endswith("?"):
            raise SystemExit(f"{lane}: the real-story part must end on its question")
    if any(n != 5 for n in per_lane.values()):
        raise SystemExit(f"five ideas a pillar, got {per_lane}")
    for item in lane_items(who):
        item.validate()
        hit = never_said(profile, f"{item.title} {item.lesson}")
        if hit:
            raise SystemExit(f"{item.key}: names '{hit}', which must never be published")
    if not WHO[who]["strategy"].startswith("<!-- tce-strategy: replace -->"):
        raise SystemExit("the strategy must replace the owner strategy file")


def print_plan(who: str, ws: str) -> None:
    profile = _profile(who)
    print(f"{who}: workspace {ws}, lane profile {profile.name}")
    print("\n[workspace_strategies] 1 row, replaces the owner strategy file "
          f"({len(WHO[who]['strategy'])} chars, {WHO[who]['language']})")
    print(f"\n[story_seed] {len(WHO[who]['seeds'])} approved ideas, each tagged with its lane")
    for lane in profile.lanes:
        print(f"  {lane.key} ({lane.label})")
        for item in lane_items(who):
            if item.meta["lane"] == lane.key:
                print(f"    {item.key:36} {item.title}")
    print(f"\n[editorial_settings] videos_per_week -> {VIDEOS_PER_WEEK}")
    print("[news_feeds] none: no news lane in the plan")


def print_live_steps(ws: str) -> None:
    print("\nAfter --apply, create the weekly schedule through the API (not SQL), as ziv on the VPS.")
    print("No daily-evidence schedule: her workspace has no calls, commits or feeds to collect.")
    body = (
        '{"enabled":true,"cadence":"weekly","weekday":0,"local_time":"07:30",'
        f'"timezone":"{TIMEZONE}","catchup_days":2,"final_stage":"drafting","window_days":7}}'
    )
    print(
        "  curl -s -X PUT http://127.0.0.1:8200/api/v1/content-runs/schedule/weekly-content "
        f'-H "Authorization: Bearer $TCE_PRIVATE_ACCESS_KEY" -H "X-Workspace-Id: {ws}" '
        f"-H 'Content-Type: application/json' -d '{body}'"
    )


# --------------------------------------------------------------------------- write


async def apply(who: str, ws_text: str) -> None:
    from sqlalchemy import select

    from tce.db.session import async_session
    from tce.editorial import lineup
    from tce.editorial.lane_seeds import seed_lane_items
    from tce.models.workspace_context import WorkspaceStrategy

    ws = uuid.UUID(ws_text)
    strategy = WHO[who]["strategy"]
    now = datetime.now(UTC).replace(tzinfo=None)
    async with async_session() as session:
        row = (
            await session.execute(select(WorkspaceStrategy).where(WorkspaceStrategy.workspace_id == ws))
        ).scalar_one_or_none()
        if row is None:
            session.add(WorkspaceStrategy(workspace_id=ws, markdown=strategy, label=WHO[who]["label"]))
            print("strategy: written")
        elif row.markdown == strategy:
            print("strategy: unchanged")
        else:
            row.markdown = strategy
            print("strategy: updated")

        counts = await seed_lane_items(session, ws, lane_items(who), author=AUTHOR, now=now)
        print(f"approved ideas: {counts}")
        await session.commit()

        settings_row_count = await lineup.set_videos_per_week(session, ws, VIDEOS_PER_WEEK)
        await session.commit()
        print(f"videos_per_week: {VIDEOS_PER_WEEK} ({settings_row_count})")


def _check_profile_env(who: str, ws: str) -> None:
    """Warn when TCE_WORKSPACE_LANE_PROFILES does not give this workspace her profile."""
    from tce.editorial.lane_profile import profile_for

    have = profile_for(ws)
    want = WHO[who]["profile"]
    if have is None or have.name != want:
        print(f"\nWARNING: TCE_WORKSPACE_LANE_PROFILES does not map {ws} to {want} "
              f"(it maps it to {have.name if have else 'nothing'}). Add {ws}:{want} and restart, "
              "or her lanes will not be used.")


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--who", required=True, choices=sorted(WHO))
    parser.add_argument("--workspace", required=True, help="her workspace uuid")
    parser.add_argument("--apply", action="store_true", help="write (default is a dry run)")
    parser.add_argument("--dry-run", action="store_true", help="the default; kept explicit")
    args = parser.parse_args()
    ws = str(uuid.UUID(args.workspace))
    validate_all(args.who)

    print_plan(args.who, ws)
    _check_profile_env(args.who, ws)
    if not args.apply or args.dry_run:
        print("\ndry run: nothing written (pass --apply to write)")
        print_live_steps(ws)
        return 0
    await apply(args.who, ws)
    print_live_steps(ws)
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
