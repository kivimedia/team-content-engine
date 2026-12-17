/* French UI for a French workspace (8-Dec-2026, IH4U, T-14573). Loaded ONLY when the
 * page is served to a login whose workspace language is "fr" (see dashboard.py); the
 * owner's pages, and the Hebrew and English workspaces, never reference this file.
 *
 * It works like i18n-he.js and covers every string that file covers (the test
 * tests/unit/test_french_workspace_screens.py fails on a Hebrew key or pattern with no
 * French entry). It translates the interface, never the content: an exact English UI
 * string, or one of the patterns below, becomes French. Her scripts, titles and notes
 * are already French and match no key, so they pass through untouched.
 *
 * French (France), "vous", short. One French word per English term:
 *   hook, opening = accroche          record (verb) = filmer
 *   recording (the act) = tournage    a recording (the file) = enregistrement
 *   save = enregistrer                take = prise          take set = séance
 *   script = script                   line = phrase         point = point
 *   topic = sujet                     idea = idée           week = semaine
 *   edit (the video) = montage        edit (a text) = modifier
 *   editor = monteur (Jennifer: monteuse)                    note = note
 *   post (noun) = publication         post, publish = publier
 *   caption (a post's text) = légende captions (on the video) = sous-titres
 *   picture = photo                   footage = images      clip = clip
 *   type (a note) = écrire            review, check = vérifier
 *   engine = moteur                   rule = règle          library = Bibliothèque
 *   settings = Réglages               spare, reserve = réserve
 * French spacing: the dictionary is written with a plain space before : ; ! ? and
 * inside « »; nb() turns it into a no-break space, so the mark never wraps alone. */
(function (root) {
  "use strict";

  var EXACT = {
    // Studio catalog navigation, example footage and practice actions.
    "Hooks": "Accroches",
    "Interviewer voice, added in the edit": "Voix de l'intervieweur, ajoutée au montage",
    "Trends": "Tendances",
    "Research trends": "Chercher des tendances",
    "Back to this week": "Retour à cette semaine",
    "Choose an opening and try it on your clip.": "Choisissez une accroche et essayez-la sur votre clip.",
    "Try this opening": "Essayer cette accroche",
    "Try on my clip": "Essayer sur mon clip",
    "Open my video": "Ouvrir ma vidéo",
    "New hooks on your footage": "Nouvelles accroches sur vos images",
    "Trend formats on your footage": "Formats tendance sur vos images",
    "Partial edit": "Montage partiel",
    "Creator reference": "Exemple d'un autre créateur",
    "Compare your footage": "Comparer vos images",
    "Choose a version": "Choisir une version",
    "With this format": "Avec ce format",
    "Original excerpt": "Extrait original",
    "How it was edited": "Comment il a été monté",
    "Still to finish": "Reste à terminer",
    "Ready to compare": "Prêt à comparer",
    "Needs a matching take": "Il faut une prise correspondante",
    "Original take": "Prise originale",
    "With this hook": "Avec cette accroche",
    "Your footage": "Vos images",
    "Try a practice clip": "Essayer un clip d'entraînement",
    "Loading the pinwheel practice clip": "Chargement du clip d'entraînement du moulin à vent",
    "The practice clip could not load. Try again.": "Le clip d'entraînement n'a pas pu se charger. Réessayez.",
    "Watch TCE edit the practice clip": "Voir TCE monter le clip d'entraînement",
    "Watch TCE edit this format": "Voir TCE monter ce format",
    "Studio illustration with original animation and synthetic audio. Your edit uses your recording.": "Illustration du studio avec animation originale et audio de synthèse. Votre montage utilise votre enregistrement.",
    "Finish as a credited remix in the original platform": "Terminer en remix crédité sur la plateforme d'origine",
    "Finish this remix in the original app.": "Terminez ce remix dans l'application d'origine.",
    "What makes a paper pinwheel spin?": "Qu'est-ce qui fait tourner un moulin à vent en papier ?",
    "What makes this pinwheel spin?": "Qu'est-ce qui fait tourner ce moulin à vent ?",
    "Word behind you": "Un mot derrière vous",
    "Punch-in zoom on the key word": "Zoom rapide sur le mot clé",
    "Headline word by word": "Titre mot par mot",
    "Whip into the first line": "Transition rapide vers la première phrase",
    "Freeze frame with a stamp": "Arrêt sur image avec un tampon",
    "Split screen: before and after": "Écran partagé : avant et après",
    "Big number": "Un grand chiffre",
    "Black and white to color": "Du noir et blanc à la couleur",
    "Proof pops in under you": "La preuve apparaît sous vous",
    "Background jump": "Changement de décor soudain",
    "Window grows to full screen": "Une fenêtre qui passe en plein écran",
    "Outline title behind you": "Titre en contour derrière vous",
    "Answer a viewer comment": "Répondre au commentaire d'un spectateur",
    "Show the payoff, then rewind": "Montrer le résultat, puis revenir en arrière",
    "Blind A/B reveal": "Révélation d'un test A/B à l'aveugle",
    "Replay the mistake": "Rejouer l'erreur",
    "Hands and sound first": "Les mains et le son d'abord",
    "Beat the clock": "Course contre la montre",
    "Good, better, best": "Bien, mieux, parfait",
    "A book for every letter": "Un livre pour chaque lettre",
    "What they think vs the reality": "Ce qu'on croit et la réalité",
    "A day in my life": "Une journée dans ma vie",
    "What it really costs": "Ce que ça coûte vraiment",
    "Things I would never do again": "Ce que je ne referais jamais",
    "Answer a search with a demo": "Répondre à une recherche par une démo",
    "Test a viewer's comment": "Tester le commentaire d'un spectateur",
    "Follow a progress challenge": "Suivre un défi de progression",
    "React with a source on screen": "Réagir avec la source à l'écran",
    "Build a beat-timed montage": "Créer un montage calé sur le rythme",
    "Run a blind A/B comparison": "Faire une comparaison A/B à l'aveugle",
    // Navigation and frame
    "Today": "Aujourd'hui",
    "Topics": "Sujets",
    "This week": "Cette semaine",
    "Record": "Filmer",
    "Library": "Bibliothèque",
    "Settings": "Réglages",
    "Sections": "Rubriques",
    "Back to KM BOT": "Retour à KM BOT",
    "Back to Today": "Retour à Aujourd'hui",
    "Talk with TCE": "Parler avec TCE",
    "Loading": "Chargement",
    "Opening your workspace": "Ouverture de votre espace de travail",
    "Editorial workspace": "Espace éditorial",
    "TCE Recording Studio": "Studio de tournage TCE",
    // Recording studio: queue and opening step
    "Walking studio": "Studio en marchant",
    "Loading your scripts": "Chargement de vos scripts",
    "This recording sitting": "Cette séance de tournage",
    "Short": "Court",
    "Medium": "Moyen",
    "Regular": "Normal",
    "10–20 sec": "10 à 20 s",
    "30–60 sec": "30 à 60 s",
    "2–3 min": "2 à 3 min",
    "Script estimate": "Durée estimée du script",
    "Suggested": "Suggéré",
    "Hook idea": "Idée d'accroche",
    "Spoken hook": "Accroche orale",
    "Opening line": "Phrase d'accroche",
    "No hook yet": "Pas encore d'accroche",
    "Super short": "Très court",
    "1m video": "Vidéo de 1 min",
    "Regular length": "Durée normale",
    "Trend": "Tendance",
    "No hook assigned": "Aucune accroche attribuée",
    // T-28929: the label opens a hook picker.
    "Pick one": "En choisir une",
    "Pick a visual hook": "Choisir une accroche visuelle",
    "Recommended for this video": "Recommandée pour cette vidéo",
    "Hook library": "Bibliothèque d'accroches",
    "Loading the hook library": "Chargement de la bibliothèque d'accroches",
    "Putting it on this video": "Ajout à cette vidéo",
    "Ready to record": "Prêt à filmer",
    // 15-Dec (QC): the four tabs on Hooks and Trends, and a published video's folds.
    "Research": "Recherche",
    "Not ready yet": "Pas encore prêt",
    "Storytelling": "Récits",
    "Classic formats": "Formats classiques",
    "Stats": "Statistiques",
    "Editing": "Montage",
    "Publishing": "Publication",
    "Posted outside TCE, so there are no numbers to read here yet.": "Publiée hors de TCE : pas encore de chiffres à lire ici.",
    "Posted. Its numbers are not read yet.": "Publiée. Ses chiffres ne sont pas encore lus.",
    "Posted. LinkedIn does not share its numbers with TCE.": "Publiée. LinkedIn ne partage pas ses chiffres avec TCE.",
    "No numbers given yet": "Pas encore de chiffres",
    // 17-Dec (Angel): the Library's top card, the three published videos doing best.
    "Top 3 videos": "Top 3 des vidéos",
    "Your published videos with the most views and engagement (likes, comments and shares), on every platform TCE reads. It changes by itself when the top 3 changes.": "Vos vidéos publiées avec le plus de vues et d’engagement (j’aime, commentaires et partages), sur chaque plateforme que TCE lit. Il se met à jour tout seul quand le top 3 change.",
    "No numbers yet. Once a published video's numbers are read, the three doing best show here.": "Pas encore de chiffres. Dès que les chiffres d’une vidéo publiée sont lus, les trois meilleures s’affichent ici.",
    // 15-Dec (QC): a video's cover and its styles.
    "Cover": "Couverture",
    "Drawn when you open this, from the edit and its topic.": "Créée à l’ouverture, à partir du montage et de son sujet.",
    "Drawing the cover": "Création de la couverture",
    "Drawing another style": "Création d’un autre style",
    "Each new cover uses a different style from your last ones.": "Chaque nouvelle couverture prend un style différent des dernières.",
    "Another style": "Autre style",
    "The cover could not be drawn.": "La couverture n’a pas pu être créée.",
    "A cover is made from the edit. Make the edit first.": "La couverture se fait à partir du montage. Faites d’abord le montage.",
    "Headline over you": "Titre sur vous",
    "Key word on dark": "Mot clé sur fond sombre",
    "Label bar": "Bandeau",
    "Caption and sticker": "Légende et autocollant",
    // 15-Dec (QC): the video color, now on Settings.
    "Video color": "Couleur des vidéos",
    "From the footage": "Selon les images",
    "Each video picks its color from its own footage. Choose one to use it on every video.": "Chaque vidéo prend sa couleur dans ses propres images. Choisissez-en une pour l’utiliser sur toutes les vidéos.",
    "Saved. Your next edits use this color.": "Enregistré. Les prochains montages utilisent cette couleur.",
    "Saved. Each video picks its color from its footage.": "Enregistré. Chaque vidéo prend sa couleur dans ses images.",
    // 1-Dec (QC call): the number from the script, hers to change, and the hook swap menu.
    "Your number": "Votre chiffre",
    "Use this number": "Utiliser ce chiffre",
    "Use the script's number": "Utiliser le chiffre du script",
    "Rewrite the opening around a number": "Réécrire l'accroche autour d'un chiffre",
    "No number yet": "Pas encore de chiffre",
    "Swap hook": "Changer d'accroche",
    "Swap it for another hook": "La remplacer par une autre accroche",
    "Are you sure you want the number hook on this one? Maybe one of these":
      "Voulez-vous vraiment l'accroche avec un chiffre ici ? Peut-être plutôt l'une de celles-ci",
    // T-28433: the visual hook TCE recommends when a video has none.
    "Recommended visual hook": "Accroche visuelle recommandée",
    "Or one of these": "Ou l'une de celles-ci",
    "No visual hook on this video": "Pas d'accroche visuelle sur cette vidéo",
    "Decide later": "Décider plus tard",
    "See the recommended hook": "Voir l'accroche recommandée",
    "Offer me one": "M'en proposer une",
    "Visual hook": "Accroche visuelle",
    "Visual hook, recommended": "Accroche visuelle, recommandée",
    "See it and others": "La voir, et d'autres",
    "No visual hook": "Pas d'accroche visuelle",
    "Use this hook": "Utiliser cette accroche",
    "TCE is updating. Still putting the hook on, one moment.": "TCE se met à jour. J'ajoute toujours l'accroche, un instant.",
    "TCE is updating. Still checking your opening, one moment.": "TCE se met à jour. Je vérifie toujours votre ouverture, un instant.",
    "Switching": "Changement en cours",
    "It fits any opening.": "Il convient à toutes les accroches.",
    "Saved. The edit puts this number on the screen.": "Enregistré. Le montage affiche ce chiffre à l'écran.",
    "Your script has no number that fits this hook. Type one you can stand behind, let TCE rewrite the opening around a real number, or pick another hook.":
      "Votre script n'a aucun chiffre qui convient à cette accroche. Écrivez-en un que vous pouvez assumer, laissez TCE réécrire l'accroche autour d'un vrai chiffre, ou choisissez une autre accroche.",
    "Checking the source and rewriting your opening.": "Vérification de la source et réécriture de votre accroche.",
    "Your script and its attached sources have no figure for this opening. Choose another hook or enter a number you can verify.":
      "Votre script et ses sources n'ont aucun chiffre pour cette accroche. Choisissez une autre accroche ou saisissez un chiffre vérifiable.",
    "The writer added a figure outside this video's script and sources. Choose another hook or enter a number you can verify.":
      "Le rédacteur a ajouté un chiffre absent du script et des sources de cette vidéo. Choisissez une autre accroche ou saisissez un chiffre vérifiable.",
    "Checking the source for the opening.": "Vérification de la source de l'accroche.",
    "Say the number and its unit clearly in your opening line.":
      "Dites clairement le chiffre et son unité dans votre première phrase.",
    "TCE puts the figure on screen when you say it.": "TCE affiche le chiffre à l'écran quand vous le dites.",
    "The opening is ready.": "L'accroche est prête.",
    "Your current take keeps its script. The new opening is ready for a new take.":
      "Votre prise actuelle garde son script. La nouvelle accroche est prête pour une nouvelle prise.",
    "This video has left the recording queue.": "Cette vidéo a quitté la liste à filmer.",
    "The writer is still working. Your current take is saved.":
      "Le rédacteur travaille encore. Votre prise actuelle est enregistrée.",
    "Choose a script to open the camera.": "Choisissez un script pour ouvrir la caméra.",
    "Tap one and the camera opens. Each idea keeps its own clips, so you can move between scripts without losing a take.":
      "Touchez-en un et la caméra s'ouvre. Chaque idée garde ses propres clips : vous pouvez passer d'un script à l'autre sans perdre une prise.",
    "Nothing is ready to record yet": "Rien n'est encore prêt à filmer",
    "Choose your topics in Topics and prepare their scripts from This week.":
      "Choisissez vos sujets dans Sujets et préparez leurs scripts depuis Cette semaine.",
    "Step 1 of 2": "Étape 1 sur 2",
    "Choose how it opens": "Choisissez l'accroche",
    "How it opens. The whole script, points and lines, is written to follow from the opening you pick.":
      "L'accroche. Tout le script, points et phrases, est écrit pour découler de l'accroche choisie.",
    "Ask for more openings": "Demander plus d'accroches",
    "Choose the opening": "Choisir l'accroche",
    "Pick how it opens. The whole script, points and lines, is written to follow from that opening.":
      "Choisissez l'accroche. Tout le script, points et phrases, est écrit pour en découler.",
    "Switching to this opening and its whole script": "Passage à cette accroche et à son script complet",
    "Writing the whole script for this opening": "Rédaction du script complet pour cette accroche",
    "The opening was not changed. Try again in a minute.": "L'accroche n'a pas été changée. Réessayez dans une minute.",
    "Still writing after ten minutes, so the opening was not changed yet. Pick it again in a few minutes.":
      "Toujours en rédaction après dix minutes : l'accroche n'a pas encore été changée. Choisissez-la de nouveau dans quelques minutes.",
    "The whole script for this opening could not be written, so the opening was not changed and the script you have still matches its first line. Try again in a minute.":
      "Le script complet pour cette accroche n'a pas pu être rédigé : l'accroche n'a pas été changée et votre script correspond toujours à sa première phrase. Réessayez dans une minute.",
    "Choose another opening, or fix the line in the script first.":
      "Choisissez une autre accroche, ou corrigez d'abord la phrase dans le script.",
    "Creating the packet version with this opening": "Préparation d'une version avec cette accroche",
    "Recommended": "Recommandé",
    "Use this opening": "Utiliser cette accroche",
    "Open the script": "Ouvrir le script",
    "That script is not ready to record yet. Here is what is.":
      "Ce script n'est pas encore prêt à filmer. Voici ce qui l'est.",
    "Could not load scripts": "Impossible de charger les scripts",
    // Recording studio: camera and teleprompter
    "Front camera": "Caméra avant",
    "Framing tip: hold the phone at arm's length on the wide lens, with a little sky or wall above your head. It leaves room for text and keeps your head in the frame.":
      "Conseil de cadrage : tenez le téléphone à bout de bras, objectif grand angle, avec un peu de ciel ou de mur au-dessus de la tête. Cela laisse de la place au texte et garde votre tête dans le cadre.",
    "Camera and microphone start only when you press Record.":
      "La caméra et le micro ne démarrent que lorsque vous appuyez sur Filmer.",
    "Recording": "Tournage",
    "Recording interrupted. Check the camera before continuing.":
      "Tournage interrompu. Vérifiez la caméra avant de continuer.",
    "Points": "Points",
    "Full script": "Script complet",
    "Reader mode": "Mode lecture",
    "Jump to a point": "Aller à un point",
    "Next points": "Points suivants",
    "Earlier points": "Points précédents",
    "Swap words and video": "Inverser texte et vidéo",
    "Words over the video": "Texte sur la vidéo",
    "Text size": "Taille du texte",
    "Bigger text": "Texte plus grand",
    "Smaller text": "Texte plus petit",
    "Darker background": "Fond plus sombre",
    "Lighter background": "Fond plus clair",
    "Scroll the words by themselves": "Faire défiler le texte tout seul",
    "Speed": "Vitesse",
    "Faster scrolling": "Défilement plus rapide",
    "Slower scrolling": "Défilement plus lent",
    "Words a minute": "Mots par minute",
    "Auto-scroll on: the words move by themselves once you press Record.":
      "Défilement auto activé : le texte avance tout seul dès que vous appuyez sur Filmer.",
    "Auto-scroll off: the words move only when you scroll them.":
      "Défilement auto désactivé : le texte n'avance que si vous le faites défiler.",
    "Opening": "Accroche",
    "Change": "Changer",
    "Recording controls": "Commandes de tournage",
    "Pause": "Pause",
    "Resume": "Reprendre",
    "Stop": "Arrêter",
    "keep this take": "garder cette prise",
    "Finish": "Terminer",
    "send for editing": "envoyer au montage",
    "Paused. The current clip is still open.": "En pause. Le clip en cours est toujours ouvert.",
    "Clip saved and checked for camera and microphone tracks.": "Clip enregistré, pistes caméra et micro vérifiées.",
    "Nothing recorded yet, so there is nothing to send for editing.":
      "Rien n'est encore filmé, il n'y a donc rien à envoyer au montage.",
    "Assembling clips and checking audio": "Assemblage des clips et vérification du son",
    "Sending a clip that did not get through before": "Envoi d'un clip qui n'était pas passé",
    "Sending the end of the last clip before building the video":
      "Envoi de la fin du dernier clip avant de créer la vidéo",
    "Session saved as one editable recording. Every source clip is retained.":
      "Séance enregistrée en un seul enregistrement modifiable. Tous les clips sources sont conservés.",
    "Save this clip before switching?": "Enregistrer ce clip avant de changer ?",
    "The clip will stay with this script. The next script opens as soon as the bytes are safe on this phone.":
      "Le clip restera avec ce script. Le script suivant s'ouvre dès que le clip est bien enregistré sur ce téléphone.",
    "Stay here": "Rester ici",
    "Save clip and switch": "Enregistrer le clip et changer",
    // Finish, once (8-Oct): the note and the progress card on the list
    "Sending your take for editing": "Envoi de votre prise au montage",
    "This carries on in the background. In a moment you are back on your list, with its progress at the top.":
      "Cela continue en arrière-plan. Dans un instant, vous revenez à votre liste, avec l'avancement en haut.",
    "The take you just sent": "La prise que vous venez d'envoyer",
    "Editing progress": "Avancement du montage",
    "Hide this": "Masquer",
    "Your take": "Votre prise",
    "Put it together again": "Relancer l'assemblage",
    "See it in the Library": "La voir dans la Bibliothèque",
    "Sending the last clip from this phone": "Envoi du dernier clip depuis ce téléphone",
    "Sending the last clip from this phone.": "Envoi du dernier clip depuis ce téléphone.",
    "Putting the clips together and checking the sound": "Assemblage des clips et vérification du son",
    "Putting the clips together and checking the sound.": "Assemblage des clips et vérification du son.",
    "Editing the video": "Montage de la vidéo",
    "Editing the video.": "Montage de la vidéo.",
    "Sending the last clip in the background. You can leave this page.":
      "Envoi du dernier clip en arrière-plan. Vous pouvez quitter cette page.",
    "Sending the last clip in the background. You can leave this page: it carries on from any TCE page.":
      "Envoi du dernier clip en arrière-plan. Vous pouvez quitter cette page : l'envoi continue depuis n'importe quelle page TCE.",
    "Not sent yet: the rest of the take is kept on this phone and sent again in a few seconds, from any TCE page.":
      "Pas encore envoyé : le reste de la prise est gardé sur ce téléphone et renvoyé dans quelques secondes, depuis n'importe quelle page TCE.",
    "Saving your take in the background. You can keep working.":
      "Enregistrement de votre prise en arrière-plan. Vous pouvez continuer à travailler.",
    "Your take has not arrived yet. It is kept on this phone and sent again in a few seconds.":
      "Votre prise n'est pas encore arrivée. Elle est gardée sur ce téléphone et renvoyée dans quelques secondes.",
    "A clip did not arrive and could not be saved. The rest of the take is still sent for editing.":
      "Un clip n'est pas arrivé et n'a pas pu être enregistré. Le reste de la prise part quand même au montage.",
    "Nothing was recorded, so there was nothing to send for editing.":
      "Rien n'a été filmé, il n'y avait donc rien à envoyer au montage.",
    "Your take is saved and on its way to editing.": "Votre prise est enregistrée et part au montage.",
    // 10-Dec-2026 (T-28457): the take's progress, and whether TCE has to stay open
    "Sending your take from this phone.": "Envoi de votre prise depuis ce téléphone.",
    "Keep TCE open on this phone until it says saved.":
      "Gardez TCE ouvert sur ce téléphone jusqu'à ce qu'il indique que c'est enregistré.",
    "You can leave TCE: this phone keeps sending when it can. It is fastest with TCE open.":
      "Vous pouvez quitter TCE : ce téléphone continue l'envoi dès qu'il le peut. C'est plus rapide avec TCE ouvert.",
    "Your video is on the server.": "Votre vidéo est sur le serveur.",
    "Recorded. Its video is still on its way from your phone.":
      "Filmée. Sa vidéo est encore en route depuis votre téléphone.",
    "Recorded": "Filmée",
    "Its video is still on its way from your phone. Opening TCE on that phone sends it.":
      "Sa vidéo est encore en route depuis votre téléphone. Ouvrir TCE sur ce téléphone l'envoie.",
    "No answer from the server": "Pas de réponse du serveur",
    "Open the Library": "Ouvrir la Bibliothèque",
    "Being put together for editing": "Assemblage pour le montage",
    "Handing the clips to TCE.": "Transmission des clips à TCE.",
    "Putting the clips together and checking the sound. You do not have to wait for this.":
      "Assemblage des clips et vérification du son. Inutile d'attendre.",
    "Saved as one video. The edit starts in a moment.":
      "Enregistré en une seule vidéo. Le montage commence dans un instant.",
    "Edited. It is waiting for you in the Library.": "Montage terminé. La vidéo vous attend dans la Bibliothèque.",
    "This take was replaced by a newer version.": "Cette prise a été remplacée par une version plus récente.",
    "The edit stopped. Open it in the Library to see why.":
      "Le montage s'est arrêté. Ouvrez-le dans la Bibliothèque pour voir pourquoi.",
    "The video was not put together. Press the button below to try again.":
      "La vidéo n'a pas été assemblée. Appuyez sur le bouton ci-dessous pour réessayer.",
    "Could not check on it just now. Trying again in a moment.":
      "Impossible de vérifier pour l'instant. Nouvel essai dans un instant.",
    // Workspace: pages, headings, buttons
    "Start recording": "Commencer à filmer",
    "Topic": "Sujet",
    "No script yet": "Pas encore de script",
    "Script ready": "Script prêt",
    "Post": "Publication",
    "Opening the conversation": "Ouverture de la conversation",
    "Needs you": "Vous attend",
    "Needs you.": "Vous attend.",
    "Done.": "Fait.",
    "Done": "Fait",
    "Ask for a rewrite": "Demander une réécriture",
    "Your request is done": "Votre demande est traitée",
    "Your notes on this video": "Vos notes sur cette vidéo",
    "Your angle": "Votre angle",
    "You": "Vous",
    "Written by you.": "Écrit par vous.",
    "Working on your request": "Votre demande est en cours",
    "Working on it.": "En cours.",
    "Why this is yours": "Pourquoi c'est pour vous",
    "Why now": "Pourquoi maintenant",
    "Who it helps": "À qui ça sert",
    "When to post": "Quand publier",
    "What to ask for": "Quoi demander",
    "What they should take away": "Ce qu'ils doivent retenir",
    "Use the new version": "Utiliser la nouvelle version",
    "Undone.": "Annulé.",
    "Undo": "Annuler",
    "Type instead of talking": "Écrire au lieu de parler",
    "Title": "Titre",
    "This week's list": "La liste de la semaine",
    "This idea": "Cette idée",
    "The point": "Le point clé",
    "The engine is not available right now.": "Le moteur n'est pas disponible pour l'instant.",
    "Talk it through first": "En parler d'abord",
    "Talk about this week": "Parler de cette semaine",
    "Talk about this topic": "Parler de ce sujet",
    "Talk about this script": "Parler de ce script",
    "Talk about this": "En parler",
    "Talk about the whole week": "Parler de la semaine",
    "Sending": "Envoi",
    "Send": "Envoyer",
    "Script being written": "Script en cours de rédaction",
    "Script": "Script",
    "Scheduled": "Programmé",
    "Say something first.": "Dites d'abord quelque chose.",
    "Saving": "Enregistrement en cours",
    "Save": "Enregistrer",
    "Restore": "Restaurer",
    "Restoring": "Restauration",
    "Record it this week": "Filmer cette semaine",
    "Ready to post": "Prêt à publier",
    "Reading your week": "Lecture de votre semaine",
    "Reading your settings": "Lecture de vos réglages",
    "Reading your notes back": "Relecture de vos notes",
    "Making Jennifer's first edit of this video; your notes go in right after":
      "Jennifer fait le premier montage de cette vidéo ; vos notes seront intégrées juste après",
    "Reading what you have recorded": "Lecture de ce que vous avez filmé",
    "Reading this week's list": "Lecture de la liste de la semaine",
    "Reading the ideas waiting for you": "Lecture des idées qui vous attendent",
    "Put back": "Remettre",
    "Proposed change": "Modification proposée",
    "Prepare the script": "Préparer le script",
    "Posted": "Publié",
    "Posting now": "Publication en cours",
    "Point": "Point",
    "Pick one, or say what you want changed.": "Choisissez-en une, ou dites ce que vous voulez changer.",
    "Parts of the script": "Parties du script",
    "Outline": "Plan",
    "Or say exactly what you want changed...": "Ou dites exactement ce que vous voulez changer...",
    "Opening the topic": "Ouverture du sujet",
    "Opening the script": "Ouverture du script",
    "Openings": "Accroches",
    "One more": "Une de plus",
    "One fewer": "Une de moins",
    "Not this week, keep as a spare": "Pas cette semaine, garder en réserve",
    "Nothing said yet": "Rien n'a encore été dit",
    "No ideas match this filter.": "Aucune idée ne correspond à ce filtre.",
    "Make it sound more like me": "Que ça me ressemble davantage",
    "Make it shorter": "Plus court",
    "Make it more practical": "Plus concret",
    "Make it more opinionated": "Plus tranché",
    "Make it less corporate": "Moins institutionnel",
    "Line": "Phrase",
    "Jennifer's rules": "Les règles de Jennifer",
    "Jennifer has a question.": "Jennifer a une question.",
    "In this week's list.": "Dans la liste de la semaine.",
    "In the reserve list.": "Dans la liste de réserve.",
    "Give notes on the new version": "Donner des notes sur la nouvelle version",
    "Filter topics": "Filtrer les sujets",
    "Filter recordings": "Filtrer les enregistrements",
    "Everything you have recorded, and what happened to it.": "Tout ce que vous avez filmé, et ce qu'il est devenu.",
    "Edit": "Modifier",
    "Download the edit": "Télécharger le montage",
    "Download": "Télécharger",
    "Style": "Style",
    // 11-Nov: pictures for the Creatorz writer
    "Pictures": "Photos",
    "Add a picture": "Ajouter une photo",
    "Remove": "Retirer",
    "Remove this picture?": "Retirer cette photo ?",
    "What does this picture show? One short line.": "Que montre cette photo ? Une phrase courte.",
    "Adding the picture": "Ajout de la photo",
    "Picture added. Make the Creatorz version again to use it.":
      "Photo ajoutée. Refaites la version Creatorz pour l'utiliser.",
    "Picture removed. Make the Creatorz version again to leave it out.":
      "Photo retirée. Refaites la version Creatorz pour l'enlever.",
    "Add a PNG, JPEG or WebP picture": "Ajoutez une photo PNG, JPEG ou WebP",
    "This file is not a real PNG, JPEG or WebP picture": "Ce fichier n'est pas une vraie photo PNG, JPEG ou WebP",
    "A video holds at most 8 pictures. Remove one first.":
      "Une vidéo contient 8 photos au maximum. Retirez-en une d'abord.",
    "The picture is larger than the 15 MB limit": "La photo dépasse la limite de 15 Mo",
    "Say what the picture shows in one short line, up to 120 characters":
      "Dites ce que montre la photo en une phrase courte, 120 caractères maximum",
    "This video has no edit to add pictures to yet": "Cette vidéo n'a pas encore de montage auquel ajouter des photos",
    "Adding the picture...": "Ajout de la photo...",
    "This picture file is empty": "Ce fichier photo est vide",
    "This video has no such picture": "Cette photo n'existe pas dans cette vidéo",
    "The picture has too many pixels (over 40 million)": "La photo a trop de pixels (plus de 40 millions)",
    "This picture's file is missing": "Le fichier de cette photo est introuvable",
    "Creatorz again": "Refaire Creatorz",
    "Did not go out": "Non publié",
    "Description": "Description",
    "Could not load": "Chargement impossible",
    "Choose when to post first.": "Choisissez d'abord quand publier.",
    "Choose this week's topics": "Choisir les sujets de la semaine",
    "Caption": "Légende",
    "Being changed": "En cours de modification",
    // The post card (5-Oct): download the finished video, copy each post.
    "Your video and posts": "Votre vidéo et vos publications",
    "Ready to copy": "Prêt à copier",
    "Copy": "Copier",
    "Copied": "Copié",
    "Copied. Paste it in the app.": "Copié. Collez-le dans l'application.",
    "Could not copy. Select the text and copy it yourself.":
      "Copie impossible. Sélectionnez le texte et copiez-le vous-même.",
    "Tags (comma separated)": "Tags (séparés par des virgules)",
    "Write the posts": "Rédiger les publications",
    "Write them again": "Les réécrire",
    "Change the posts": "Modifier les publications",
    "Ask for a change to the posts": "Demander une modification des publications",
    "For example: shorter, and open with the question": "Par exemple : plus court, et commencer par la question",
    "Writing your posts. This card fills in when they are ready.":
      "Rédaction de vos publications. Cette carte se remplit quand elles sont prêtes.",
    "Writing the posts on your subscription. This card fills in when they are ready.":
      "Rédaction des publications. Cette carte se remplit quand elles sont prêtes.",
    "Changing the posts on your subscription. This card updates when they are ready.":
      "Modification des publications. Cette carte se met à jour quand elles sont prêtes.",
    "Say what should change first.": "Dites d'abord ce qui doit changer.",
    // The worker line on Today (content_runs worker status).
    "No subscription worker has reported in the last 3 minutes. Jobs start when the desktop worker checks in.":
      "L'ordinateur qui rédige le contenu ne s'est pas signalé depuis 3 minutes. Le travail commencera dès qu'il se reconnectera.",
    "All your ideas and this week": "Toutes vos idées et cette semaine",
    "Talk to Jennifer": "Parler à Jennifer",
    "Close the conversation": "Fermer la conversation",
    "Close the notes. They stay saved.": "Fermer les notes. Elles restent enregistrées.",
    "What this conversation may do": "Ce que cette conversation peut faire",
    "Discuss": "Discuter",
    "Propose changes": "Proposer des changements",
    "Say what you think. Nothing changes unless you accept it.":
      "Dites ce que vous pensez. Rien ne change sans votre accord.",
    "Read replies out loud": "Lire les réponses à voix haute",
    "Read aloud": "Lecture à voix haute",
    "Replies will be read out loud.": "Les réponses seront lues à voix haute.",
    "Replies stay silent.": "Les réponses restent silencieuses.",
    "Checking again every few seconds": "Nouvelle vérification toutes les quelques secondes",
    "Your next useful action.": "Votre prochaine action utile.",
    "scripts ready": "scripts prêts",
    "scripts ready this week": "scripts prêts cette semaine",
    "need a decision": "à décider",
    "changes to review": "changements à vérifier",
    "being edited": "en montage",
    // 23-Oct: the leaks the Hebrew every-screen test listed, and the lane chips' "All".
    "unedited": "non montés",
    "unreviewed": "non vérifiés",
    "What is waiting": "Ce qui attend",
    "All": "Tout",
    "Filter by kind of idea": "Filtrer par type d'idée",
    "This week's recording list": "La liste à filmer de la semaine",
    "Notifications are blocked in your browser settings.":
      "Les notifications sont bloquées dans les réglages de votre navigateur.",
    "Type": "Écrire",
    "Pause where something is wrong, then tap Type to write a note.":
      "Mettez en pause là où quelque chose ne va pas, puis touchez Écrire pour ajouter une note.",
    "is first.": "passe en premier.",
    "Record this one": "Filmer celui-ci",
    "Open the topic": "Ouvrir le sujet",
    "Open it": "L'ouvrir",
    "Record first": "Filmer en premier",
    "Start a new take set": "Nouvelle séance",
    "Where it came from": "Origine de l'idée",
    "Where ideas came from": "Origine des idées",
    "Other views": "Autres vues",
    "Other topic views": "Autres vues des sujets",
    "All ideas": "Toutes les idées",
    "From my calls": "De mes appels",
    "From my builds": "De mes projets",
    "From the news": "De l'actualité",
    "Copywriting ideas": "Idées de rédaction publicitaire",
    "Needs review": "À examiner",
    "AI work": "Travail de l'IA",
    "TCE rewrites the pitch and any existing script, then returns the idea to Needs review.":
      "TCE réécrit la proposition et le script existant, le cas échéant, puis remet l'idée dans « À examiner ».",
    "Rewriting the script": "Réécriture du script",
    "Script rewrite stopped": "Réécriture du script interrompue",
    "Retry script rewrite": "Relancer la réécriture du script",
    "Script updated": "Script mis à jour",
    "TCE will return the updated pitch and script to Needs review.":
      "TCE remettra la proposition et le script mis à jour dans « À examiner ».",
    "Improved by AI": "Améliorée par l'IA",
    "Previous pitch": "Proposition précédente",
    "Checking sources": "Vérification des sources",
    "Rewriting the pitch": "Réécriture de la proposition",
    "Rewrite stopped": "Réécriture interrompue",
    "No rewrite saved": "Aucune réécriture enregistrée",
    "Retry rewrite": "Relancer la réécriture",
    "TCE will rewrite this pitch and return it to Needs review.":
      "TCE réécrira cette proposition et la remettra dans « À examiner ».",
    "Best matches": "Les plus pertinents",
    "Calls": "Appels",
    "Code": "Code",
    "AI news": "Actus IA",
    "Evergreen": "Intemporel",
    "About software": "Sur les logiciels",
    "Later": "Plus tard",
    "Put away": "Mis de côté",
    "Change how many a week": "Changer le nombre par semaine",
    "Take out of the week": "Retirer de la semaine",
    "Still to do": "À faire",
    "Uploading": "Envoi en cours",
    "Being edited": "En montage",
    "Needs your review": "À vérifier",
    "Ready": "Prêt",
    "Published": "Publié",
    "Everything": "Tout",
    "Archived": "Archivé",
    // 1-Dec (QC call): the Library's four steps, and the card's icons and more menu.
    "Newly recorded": "Nouvelles vidéos",
    "Pending editing": "À monter",
    "Pending publishing": "À publier",
    "Where your videos are": "Où en sont vos vidéos",
    "Everything you recorded that you have not watched yet. Watch the edit: if it is fine it moves to Pending publishing.":
      "Tout ce que vous avez filmé et pas encore regardé. Regardez le montage : s'il vous convient, la vidéo passe dans À publier.",
    "Videos you asked to change. When the change is made they move to Pending publishing.":
      "Les vidéos que vous avez demandé de modifier. Une fois la modification faite, elles passent dans À publier.",
    "Watched and ready. Post or schedule them. To change one, ask Jennifer and it goes back to Pending editing.":
      "Regardées et prêtes. Publiez-les ou programmez-les. Pour en modifier une, demandez à Jennifer et elle revient dans À monter.",
    "None right now": "Aucune pour l'instant",
    "Nothing new to watch.": "Rien de nouveau à regarder.",
    "No change is being made.": "Aucune modification en cours.",
    "Nothing is waiting to go out.": "Rien n'attend d'être publié.",
    "Download the video": "Télécharger la vidéo",
    "Download the original": "Télécharger l'original",
    "More": "Plus",
    "Videos a week": "Vidéos par semaine",
    "Open this week": "Ouvrir cette semaine",
    "How your posts read": "Le ton de vos publications",
    "Your post rules": "Vos règles de publication",
    "Until you write your own, your posts follow our starting rule: no call to action. They never ask the reader for anything.":
      "Tant que vous n'avez pas écrit les vôtres, vos publications suivent notre règle de départ : aucun appel à l'action. Elles ne demandent jamais rien au lecteur.",
    "For example: short and friendly, no hashtags, end with a question.":
      "Par exemple : court et sympathique, sans hashtags, finir par une question.",
    "Save the rules": "Enregistrer les règles",
    "Notifications": "Notifications",
    "Change the visual": "Changer le visuel",
    "Your opening": "Votre ouverture",
    "The whole script follows the opening you choose.": "Le script entier suit l’ouverture choisie.",
    "Open my script": "Ouvrir mon script",
    "Play preview": "Voir l’aperçu",
    "Pause preview": "Mettre en pause",
    "Replay preview": "Revoir l’aperçu",
    "Why this opening": "Pourquoi cette ouverture",
    "Example of the first 3 seconds": "Exemple des trois premières secondes",
    "Practice example": "Exemple de démonstration",
    "This example is unavailable. You can still read your script.": "Cet exemple est indisponible. Vous pouvez toujours lire votre script.",
    "Read with this visual": "Lire avec ce visuel",
    "Other openings or write my own": "Autres ouvertures ou écrire la mienne",
    "The opening changed elsewhere. Refresh to see the current one.": "L’ouverture a été modifiée ailleurs. Actualisez la page pour voir la nouvelle version.",
    "This script or visual changed. Reload before recording.": "Le script ou le visuel a changé. Actualisez avant d’enregistrer.",
    "Preparing the visual for these words\u2026": "Préparation du visuel pour ce texte…",
    "Move to another video": "Déplacer vers une autre vidéo",
    "Choose a video": "Sélectionner une vidéo",
    "Remove from this video": "Retirer de cette vidéo",
    "TCE can prepare this visual from the script or approved material.": "TCE peut préparer ce visuel à partir du script ou des éléments approuvés.",
    "Read the opening as written. TCE will prepare the visual.": "Lisez l’ouverture telle quelle. TCE préparera le visuel.",
    "Using the words in your approved script.": "Le texte de votre script approuvé est conservé.",
    "Keep this opening": "Garder cette accroche",
    "Decide what is worth your time. Nothing here asks the engine for anything.":
      "Décidez de ce qui vaut votre temps. Rien ici ne sollicite le moteur.",
    "Decide what is worth your time, or add an idea of your own.":
      "Décidez de ce qui vaut votre temps, ou ajoutez une idée à vous.",
    "Add my own idea": "Ajouter ma propre idée",
    "Your idea in one line": "Votre idée en une ligne",
    "What happened, in your own words (you can leave this empty)": "Ce qui s’est passé, avec vos mots (vous pouvez laisser vide)",
    "Add it": "L’ajouter",
    "Checking it...": "Vérification...",
    "Checking your idea. You can leave this page and come back.": "Votre idée est en cours de vérification. Vous pouvez quitter cette page et revenir.",
    "It is on your list.": "Elle est dans votre liste.",
    "The check said no to this one.": "La vérification a refusé celle-ci.",
    "It is your call. You can still add it.": "C’est à vous de décider. Vous pouvez quand même l’ajouter.",
    "The checker is busy right now. Your idea is saved, and the next weekly run reads it.":
      "La vérification est occupée pour le moment. Votre idée est enregistrée, et le prochain passage de la semaine la lira.",
    "The check could not finish. Your words are saved. Look in the list before you add it again.":
      "La vérification n’a pas pu aboutir. Vos mots sont enregistrés. Regardez dans la liste avant de l’ajouter à nouveau.",
    "Write your idea in one line first.": "Écrivez d’abord votre idée en une ligne.",
    "Your idea is on your list, in Topics.": "Votre idée est dans votre liste, dans Sujets.",
    "Your idea was checked. The answer is in Topics.": "Votre idée a été vérifiée. La réponse est dans Sujets.",
    "Nothing here": "Rien ici",
    "Everything is decided. The next weekly run collects new evidence.":
      "Tout est décidé. Le prochain passage de la semaine réunira de nouveaux éléments.",
    "The order here is the order you record in.": "L'ordre ici est l'ordre dans lequel vous filmez.",
    "What still needs you: recorded, being edited, or waiting to go out.":
      "Ce qui vous attend encore : filmé, en montage, ou en attente de publication.",
    ": what she learned from your notes, and applies to every next video.":
      " : ce qu'elle a appris de vos notes et applique à chaque nouvelle vidéo.",
    "Nothing waiting on you": "Rien ne vous attend",
    "Everything you recorded has gone out. Published videos are under Published.":
      "Tout ce que vous avez filmé est publié. Les vidéos publiées sont sous Publié.",
    "How many videos you usually record in a week. Each new week starts with this many places, and this week changes too.":
      "Le nombre de vidéos que vous filmez d'habitude par semaine. Chaque nouvelle semaine commence avec autant de places, et cette semaine change aussi.",
    "Had a good week? Put more in the week anyway. This number is your usual week, not a limit.":
      "Bonne semaine ? Ajoutez-en davantage quand même. Ce nombre est votre semaine habituelle, pas une limite.",
    "Every post TCE writes for you follows this, in your words. Change it any time; the next posts follow the new version.":
      "Chaque publication que TCE rédige pour vous suit ceci, avec vos mots. Modifiez-le quand vous voulez ; les prochaines publications suivront la nouvelle version.",
    "Other": "Autre",
    // 6-Oct: every screen of the login, walked at 390px and 1280px
    // (tests/unit/test_matan_every_screen_hebrew.py). Today and its next step (today.py).
    "Find more ideas": "Trouver d'autres idées",
    "Nothing is waiting. Every idea this week's evidence produced is decided.":
      "Rien n'attend. Toutes les idées issues des éléments de la semaine sont décidées.",
    "Nothing chosen yet": "Rien de choisi pour l'instant",
    "Pick the topics worth recording and they appear here, in order.":
      "Choisissez les sujets qui valent la peine d'être filmés : ils apparaissent ici, dans l'ordre.",
    "Choose topics": "Choisir des sujets",
    "Review proposed changes": "Vérifier les changements proposés",
    "Prepare this week's scripts": "Préparer les scripts de la semaine",
    "Your script is on the way": "Votre script arrive",
    "Your scripts are on the way": "Vos scripts arrivent",
    "Each one is written for you.": "Chacun est rédigé automatiquement.",
    "Changes by voice": "Changements à la voix",
    "What the voice agent changed in the last 24 hours, newest first. Undo takes one back and keeps both versions in the history.":
      "Ce que l'agent vocal a changé ces dernières 24 heures, du plus récent au plus ancien. Annuler revient en arrière et garde les deux versions dans l'historique.",
    "This put an earlier change back.": "Ceci a annulé un changement précédent.",
    "Undoing": "Annulation",
    "Brought back.": "Rétabli.",
    "This workspace refused the request.": "Cet espace de travail a refusé la demande.",
    "Could not open this": "Impossible d'ouvrir ceci",
    // 13-Nov (T-21112): a page that lost its connection tries again by itself
    "No connection to TCE": "Pas de connexion à TCE",
    "The connection dropped while this page was loading. It tries again by itself as soon as the connection is back.":
      "La connexion a été coupée pendant le chargement de cette page. Elle réessaie toute seule dès que la connexion revient.",
    "The connection to TCE dropped while this was loading.": "La connexion à TCE a été coupée pendant le chargement.",
    "TCE did not answer in time. It may be restarting.":
      "TCE n'a pas répondu à temps. Il est peut-être en train de redémarrer.",
    "Try again": "Réessayer",
    "Trying again by itself": "Nouvel essai automatique",
    // Topics and the topic page
    "Script written": "Script rédigé",
    "Set aside by the engine: a newer run replaced it, or its news went stale. Putting it in the week brings it back.":
      "Mis de côté par le moteur : un passage plus récent l'a remplacé, ou son actualité n'est plus fraîche. Le mettre dans la semaine le fait revenir.",
    "Put in this week": "Mettre dans la semaine",
    "Save for later": "Garder pour plus tard",
    "Your ideas that did not pass": "Vos idées non retenues",
    "You said these, and the checks turned them down. Add one anyway if you still want it: it joins your topics, marked as your call.":
      "Vous les avez proposées et les vérifications les ont refusées. Ajoutez-en une quand même si vous y tenez : elle rejoint vos sujets, marquée comme votre choix.",
    "Add anyway": "Ajouter quand même",
    "Added anyway: your call": "Ajouté quand même : votre choix",
    "Adding it to your topics...": "Ajout à vos sujets...",
    "Put it away": "Mettre de côté",
    "Marked to think about.": "Marqué pour y réfléchir.",
    // 18-Nov-2026 (T-22744): the owner's four choices and their tabs.
    "Good: keep it": "Bien : à garder",
    "Needs AI work": "À retravailler par l'IA",
    "Needs my thinking": "À réfléchir",
    "Bad: ditch it": "Mauvais : à jeter",
    "Bad": "Mauvais",
    "Good: in this week's list.": "Bien : dans la liste de la semaine.",
    "Needs your thinking. It is under Needs my thinking.": "À réfléchir. L'idée est sous À réfléchir.",
    "Saved for later before the four choices. It waits under Needs my thinking.":
      "Gardée pour plus tard avant les quatre choix. Elle attend sous À réfléchir.",
    "Bad: ditched. It will not be offered again.": "Mauvais : jetée. Elle ne sera plus proposée.",
    "Saved for later. It will not be offered again until you ask.":
      "Gardée pour plus tard. Elle ne sera plus proposée tant que vous ne la demandez pas.",
    "Put away. It will not be offered again.": "Mise de côté. Elle ne sera plus proposée.",
    "Timely": "D'actualité",
    "The topic": "Le sujet",
    "The script": "Le script",
    "The thinking": "La réflexion",
    "Change any block yourself. Every change is shown as a before and after before it is kept, and every version stays in the history.":
      "Modifiez vous-même n'importe quel bloc. Chaque changement est montré avant et après avant d'être gardé, et chaque version reste dans l'historique.",
    "Read and change the script": "Lire et modifier le script",
    "History": "Historique",
    "Go back to this version": "Revenir à cette version",
    "Arranged from the idea as the engine proposed it.":
      "Organisé à partir de l'idée telle que le moteur l'a proposée.",
    "Changed by you.": "Modifié par vous.",
    "Restored from an earlier version.": "Restauré depuis une version précédente.",
    "What it rests on": "Sur quoi ça repose",
    "Claims to avoid": "Affirmations à éviter",
    "Nothing written yet.": "Rien d'écrit pour l'instant.",
    "Cancel": "Annuler",
    "Tie it harder to coaching": "Le relier davantage au coaching",
    "Take the sales angle out": "Enlever l'angle commercial",
    "Ask for it": "Le demander",
    "That is what it already says.": "C'est déjà ce qui est écrit.",
    "Before": "Avant",
    "After": "Après",
    "Keep what I have": "Garder ce que j'ai",
    "Saving the new version": "Enregistrement de la nouvelle version",
    "Saved. The previous version is in the history.": "Enregistré. La version précédente est dans l'historique.",
    "Kept what you had.": "Votre version a été gardée.",
    "Talk about the ideas as a set, before you pick one. Which of these is actually strongest? Is the mix wrong? Does any of this say what I really do? Nothing here changes a topic.":
      "Parlez des idées dans leur ensemble, avant d'en choisir une. Laquelle est vraiment la plus forte ? Le mélange est-il mauvais ? L'une d'elles dit-elle ce que je fais vraiment ? Rien ici ne change un sujet.",
    "Think out loud. In Discuss nothing changes, whatever you ask for.":
      "Réfléchissez à voix haute. En mode Discuter, rien ne change, quoi que vous demandiez.",
    "Thinking about this.": "Réflexion en cours.",
    "That turn did not finish.": "Cet échange n'a pas abouti.",
    "Review the change": "Vérifier le changement",
    "Asked. Your script is being written; it takes a few minutes.":
      "Demandé. Le script est rédigé automatiquement ; cela prend quelques minutes.",
    "Your script is being written and takes a few minutes.":
      "Le script est rédigé automatiquement et prend quelques minutes.",
    "Restored. It is saved as a new version, so nothing was lost.":
      "Restauré. C'est enregistré comme nouvelle version : rien n'est perdu.",
    // This week
    "Possible replacements": "Remplacements possibles",
    "Ready to swap in, or add to the week if it is a good one.":
      "Prêts à remplacer, ou à ajouter à la semaine si elle est bonne.",
    "Filmed": "Filmé",
    "Make first": "Mettre en premier",
    "Move up": "Monter",
    "Move down": "Descendre",
    "In reserve.": "En réserve.",
    "Build": "Construction",
    "Coaching": "Coaching",
    // Script requests (status.py): a script asked for, on its way, or stuck
    "Script asked for": "Script demandé",
    "Script waiting for your Claude limit": "Script en attente de l'abonnement",
    "Waiting for your Claude limit to reset": "En attente du renouvellement de l'abonnement",
    "Waiting to be written": "En attente de rédaction",
    "New script kept aside": "Nouveau script mis de côté",
    "New script on its way": "Nouveau script en route",
    "Script not saved": "Script non enregistré",
    "Script written, saving it": "Script rédigé, enregistrement en cours",
    "Script request lost": "Demande de script perdue",
    "Script request stopped": "Demande de script arrêtée",
    "Asked for. It is being written and saves itself when it is done.":
      "Demandé. Il est rédigé automatiquement et s'enregistre tout seul une fois terminé.",
    "Written. It is saved within five minutes, without a new model call.":
      "Rédigé. Il sera enregistré d'ici cinq minutes, sans nouvel appel au modèle.",
    "Ask for it again: it is saved without a new model call.":
      "Redemandez-le : il sera enregistré sans nouvel appel au modèle.",
    "You filmed this topic after asking for a new script, so the new one is kept aside and the script you filmed stays.":
      "Vous avez filmé ce sujet après avoir demandé un nouveau script : le nouveau est mis de côté et le script filmé reste.",
    "Written, but the request that asked for it is lost. Ask for a new script.":
      "Rédigé, mais la demande d'origine est perdue. Demandez un nouveau script.",
    "The script came back incomplete and was not saved. Ask for a new script.":
      "Le script est revenu incomplet et n'a pas été enregistré. Demandez un nouveau script.",
    // Script workshop
    "Script workshop": "Atelier du script",
    "Post versions": "Versions des publications",
    "Three at a time. Asking for more re-ranks them rather than making the list longer.":
      "Trois à la fois. En demander d'autres les reclasse au lieu d'allonger la liste.",
    "This is the one you open with": "C'est celle qui ouvre la vidéo",
    "Locked: this script has been recorded": "Verrouillé : ce script a été filmé",
    "No openings yet": "Pas encore d'accroches",
    "They are written with the script.": "Elles sont rédigées avec le script.",
    "Ask for different openings": "Demander des accroches différentes",
    "Not written.": "Pas rédigé.",
    "Nothing here yet": "Rien ici pour l'instant",
    "This part of the script has not been written.": "Cette partie du script n'a pas été rédigée.",
    "Asked. New openings are being written; it takes a few minutes.":
      "Demandé. Les nouvelles accroches sont rédigées automatiquement ; cela prend quelques minutes.",
    // Settings and notifications
    "Notifications are not available on this device.": "Les notifications ne sont pas disponibles sur cet appareil.",
    "Saved. The next posts follow these rules.": "Enregistré. Les prochaines publications suivront ces règles.",
    "Notifications are on for this device.": "Les notifications sont activées sur cet appareil.",
    "Turn off": "Désactiver",
    "Turn on notifications on this phone": "Activer les notifications sur ce téléphone",
    "New topics you asked for, scripts and edits: a buzz when each is ready.":
      "Nouveaux sujets demandés, scripts et montages : une vibration dès que chacun est prêt.",
    "This browser cannot do notifications.": "Ce navigateur ne gère pas les notifications.",
    "On iPhone, add this page to your Home Screen first (Share, then Add to Home Screen). Notifications only work from there.":
      "Sur iPhone, ajoutez d'abord cette page à votre écran d'accueil (Partager, puis Sur l'écran d'accueil). Les notifications ne fonctionnent que depuis là.",
    "Push is not configured on the server.": "Les notifications push ne sont pas configurées sur le serveur.",
    "Left off.": "Laissées désactivées.",
    "On. You will get a buzz when a script or an edit is ready.":
      "Activées. Vous recevrez une vibration quand un script ou un montage sera prêt.",
    "Off.": "Désactivées.",
    // Library: cards, states and actions (library.py, workspace.js)
    "Nothing archived": "Rien d'archivé",
    "A recording you archive, or choose not to edit after a talk, waits here.":
      "Un enregistrement que vous archivez, ou que vous choisissez de ne pas monter après une conversation, attend ici.",
    "Nothing published yet": "Rien de publié pour l'instant",
    "A video moves here once one of its posts goes out.":
      "Une vidéo arrive ici dès qu'une de ses publications est en ligne.",
    "Videos that have gone out on at least one platform.": "Les vidéos publiées sur au moins une plateforme.",
    "Appearance to match": "Apparence à respecter",
    "(optional)": "(facultatif)",
    "For example, clean-shaven and wearing a blue shirt": "Par exemple, cheveux attachés et chemise bleue",
    "Record the whole video again and use only the new take":
      "Refilmer toute la vidéo et n'utiliser que la nouvelle prise",
    "Full retake from the top": "Tout refaire depuis le début",
    "Full retake. Record the complete script from the top.": "Tout refaire. Filmez le script complet depuis le début.",
    "A video moves here once one of its posts goes out or is scheduled.":
      "Une vidéo arrive ici dès qu'une de ses publications est en ligne ou programmée.",
    "Nothing recorded yet": "Rien de filmé pour l'instant",
    "Recordings appear here as soon as the studio finishes uploading them.":
      "Les enregistrements apparaissent ici dès que le studio a fini de les envoyer.",
    "Videos that have gone out, or are scheduled to.": "Les vidéos publiées, ou programmées.",
    "Recordings you set aside. Nothing here is edited or posted. Edit this now starts the edit of one that was never edited.":
      "Les enregistrements mis de côté. Rien ici n'est monté ni publié. Monter maintenant lance le montage d'un enregistrement jamais monté.",
    "Agent talk": "Conversation avec l'agent",
    "Edited video": "Vidéo montée",
    "Archive": "Archiver",
    "Bring it back": "Le récupérer",
    "Publish": "Publier",
    "Hashtags (comma separated)": "Hashtags (séparés par des virgules)",
    "Tick at least one place to post.": "Cochez au moins un endroit où publier.",
    "Scheduling. The card shows each one as it is booked.":
      "Programmation en cours. La carte affiche chacune dès qu'elle est réservée.",
    "Posting. The card shows each link as it goes live.":
      "Publication en cours. La carte affiche chaque lien dès qu'il est en ligne.",
    "On the server. Nothing has been done to it yet.": "Sur le serveur. Rien n'a encore été fait.",
    "Being transcribed.": "Transcription en cours.",
    "Transcribed. Proofreading and the cut come next.": "Transcrit. La relecture et la coupe suivent.",
    "Being proofread on your subscription.": "Relecture en cours.",
    "Being cut and captioned.": "Coupe et sous-titres en cours.",
    "Jennifer is checking the edit.": "Jennifer vérifie le montage.",
    "Jennifer is your AI video editor. She edits each recording for you; watch it here and tell her what to change.":
      "Jennifer est votre monteuse vidéo IA. Elle monte chaque enregistrement pour vous ; regardez-le ici et dites-lui quoi changer.",
    "The cut is planned and waiting to be rendered.": "La coupe est prévue et attend le rendu.",
    "The cut would change what you said. It needs your eyes.":
      "La coupe changerait ce que vous avez dit. Elle demande votre regard.",
    "Edited and ready.": "Montée et prête.",
    "Something went wrong. The original recording is safe.":
      "Un problème est survenu. L'enregistrement original est intact.",
    "Something went wrong, and the original recording is not where TCE keeps it. Nothing more is done to it until it is found.":
      "Un problème est survenu, et l'enregistrement original n'est pas là où TCE le conserve. Rien de plus n'y est fait tant qu'il n'est pas retrouvé.",
    "Archived without an edit. Nothing is done to it until you tap Edit this now.":
      "Archivé sans montage. Rien n'est fait tant que vous ne touchez pas Monter maintenant.",
    "Edit this now": "Monter maintenant",
    "The edit stopped when the server restarted. The original recording is safe. Tap Edit this now to try again.":
      "Le montage s'est arrêté au redémarrage du serveur. L'enregistrement original est intact. Touchez Monter maintenant pour réessayer.",
    "The change stopped when the server restarted. Your last edit is kept. Ask Jennifer for the change again.":
      "La modification s'est arrêtée au redémarrage du serveur. Votre dernier montage est conservé. Redemandez la modification à Jennifer.",
    "The edit stopped when the server restarted. The original recording is safe.":
      "Le montage s'est arrêté au redémarrage du serveur. L'enregistrement original est intact.",
    // 15-Dec: Videos with an error, apart from the four steps.
    "Videos with an error": "Vidéos en erreur",
    "Videos that failed, or whose video file is missing. Each card says what happened. They stay here until the video is fixed.":
      "Vidéos qui ont échoué, ou dont le fichier vidéo est introuvable. Chaque carte dit ce qui s'est passé. Elles restent ici jusqu'à ce que la vidéo soit réparée.",
    "No video has an error.": "Aucune vidéo en erreur.",
    "The edit's video file is missing. The original recording is safe: Edit it again to make a new edit.":
      "Le fichier vidéo du montage est introuvable. L'enregistrement original est intact : refaites le montage pour en créer un nouveau.",
    "The video is missing: neither the edit nor the original recording is where TCE keeps it. Nothing can be watched or posted until it is put back.":
      "La vidéo est introuvable : ni le montage ni l'enregistrement original ne sont là où TCE les garde. Rien ne peut être regardé ni publié tant qu'elle n'est pas remise en place.",
    "Watch the edit": "Voir le montage",
    "Watch it": "La regarder",
    "Watch the original": "Voir l'original",
    "Captions": "Sous-titres",
    "Transcript": "Transcription",
    "Request an editing change": "Demander une modification du montage",
    "Edit it again": "Refaire le montage",
    "It is fine, let it through": "C'est bon, la laisser passer",
    "Ask Jennifer to check it again": "Demander à Jennifer de revérifier",
    "Record it again": "La refilmer",
    "Instagram Reel": "Reel Instagram",
    "Facebook Page": "Page Facebook",
    "YouTube Short": "Short YouTube",
    "Jennifer": "Jennifer",
    "Checked by Jennifer": "Vérifié par Jennifer",
    "Checked and fixed by Jennifer": "Vérifié et corrigé par Jennifer",
    "Jennifer is holding this": "Jennifer la retient",
    "Jennifer found something": "Jennifer a trouvé quelque chose",
    "You let it through": "Vous l'avez laissée passer",
    "Not checked": "Non vérifié",
    "Jennifer is holding this video.": "Jennifer retient cette vidéo.",
    "The planned cut would change what you said.": "La coupe prévue changerait ce que vous avez dit.",
    "Jennifer has not answered yet, so this edit used the rules. It edits itself again when her review lands.":
      "Jennifer n'a pas encore répondu, ce montage a donc suivi les règles. Il se refera tout seul quand sa vérification arrivera.",
    "Jennifer could not review this one, so the rules decided what to cut.":
      "Jennifer n'a pas pu vérifier celle-ci, les règles ont donc décidé quoi couper.",
    "Jennifer's answer was not usable, so the rules decided what to cut.":
      "La réponse de Jennifer n'était pas exploitable, les règles ont donc décidé quoi couper.",
    "Jennifer's review wants a cut that would change what you said, so the edit you have stays. Edit it again to see her cut and decide.":
      "La vérification de Jennifer demande une coupe qui changerait ce que vous avez dit : votre montage actuel reste. Refaites le montage pour voir sa coupe et décider.",
    "You changed the words after Jennifer started reading, so that review was not used. Edit it again for a fresh one.":
      "Vous avez modifié le texte après que Jennifer a commencé sa lecture : cette vérification n'a pas été utilisée. Refaites le montage pour en obtenir une nouvelle.",
    "(untitled recording)": "(enregistrement sans titre)",
    "Give her a note to fix it, or let it through if it is fine as it is.":
      "Donnez-lui une note pour corriger, ou laissez passer si c'est bien comme ça.",
    "Jennifer is checking this edit. The card shows each thing she checks as she goes.":
      "Jennifer vérifie ce montage. La carte affiche chaque point vérifié au fur et à mesure.",
    "Let this video through as it is? Jennifer's finding stays on its record.":
      "Laisser passer cette vidéo telle quelle ? La remarque de Jennifer reste dans son dossier.",
    "Let through. The video is ready, and its posts are being written.":
      "Laissée passer. La vidéo est prête et ses publications sont en cours de rédaction.",
    "Edit this video again with the tight cut and the new captions? The current edit is replaced when the new one is ready.":
      "Refaire le montage de cette vidéo avec la coupe serrée et les nouveaux sous-titres ? Le montage actuel sera remplacé quand le nouveau sera prêt.",
    "Editing it again. The card shows each step as it happens.":
      "Nouveau montage en cours. La carte affiche chaque étape au fur et à mesure.",
    "Editing it now. It left Archived: find it under Still to do, where the card shows each step.":
      "Montage en cours. La vidéo a quitté Archivé : retrouvez-la sous À faire, où la carte affiche chaque étape.",
    "Editing it now. The card shows each step as it happens.":
      "Montage en cours. La carte affiche chaque étape au fur et à mesure.",
    "Archived. It is under the Archived filter, and nothing was deleted.":
      "Archivé. C'est sous le filtre Archivé, et rien n'a été supprimé.",
    "Back in your Library.": "De retour dans votre Bibliothèque.",
    // 23-Nov (B8): a press answers at once; these say where it stands until TCE answers.
    "Starting": "Démarrage",
    "Posting": "Publication",
    "Scheduling": "Programmation",
    "Asking for the posts": "Demande des publications",
    "No answer from TCE, so this is shown as it was. The page checks again in a moment.":
      "Pas de réponse de TCE : l'affichage reste tel quel. La page revérifie dans un instant.",
    "Close": "Fermer",
    "What should change about this video? Say it the way you would say it to Jennifer, your video editor.":
      "Que faut-il changer dans cette vidéo ? Dites-le comme vous le diriez à Jennifer, votre monteuse.",
    "Added to the notes you are giving on this video. It is made with them when you tap Make the new version.":
      "Ajouté aux notes que vous donnez sur cette vidéo. Ce sera fait avec elles quand vous toucherez Créer la nouvelle version.",
    "Asked. TCE is making the change now on your subscription; this card updates as it goes.":
      "Demandé. TCE fait la modification maintenant ; cette carte se met à jour au fur et à mesure.",
    "To bring one back, use Request an editing change.":
      "Pour en récupérer un, utilisez Demander une modification du montage.",
    // Jennifer's rules
    "Reading the rules Jennifer learned from your notes": "Lecture des règles que Jennifer a apprises de vos notes",
    "Each rule came from a note you gave on a video. Jennifer applies them to every next video, when she edits it and when she checks it. Delete one and she stops using it.":
      "Chaque règle vient d'une note que vous avez donnée sur une vidéo. Jennifer les applique à chaque nouvelle vidéo, au montage comme à la vérification. Supprimez-en une et elle cesse de l'utiliser.",
    "No rules yet": "Pas encore de règles",
    "When a note you give Jennifer on a video is about more than that one video, it shows up here.":
      "Quand une note donnée à Jennifer sur une vidéo concerne plus que cette vidéo, elle apparaît ici.",
    "Not used right now: Jennifer reads only the newest rules that fit, and this one is older. Delete a rule you no longer need to bring it back.":
      "Pas utilisée pour l'instant : Jennifer ne lit que les règles les plus récentes qui s'appliquent, et celle-ci est plus ancienne. Supprimez une règle devenue inutile pour la faire revenir.",
    "The video it came from is no longer in your Library.": "La vidéo d'origine n'est plus dans votre Bibliothèque.",
    "Delete this rule": "Supprimer cette règle",
    "Back to the Library": "Retour à la Bibliothèque",
    "Delete this rule? Jennifer stops applying it from the next video on.":
      "Supprimer cette règle ? Jennifer cessera de l'appliquer dès la prochaine vidéo.",
    "Deleted. Jennifer no longer applies that rule.": "Supprimée. Jennifer n'applique plus cette règle.",
    // The notes sheet (workspace.js, talk-voice.js; the login types its notes)
    "Jennifer is reading them.": "Jennifer les lit.",
    "The version from before these notes was put back.": "La version d'avant ces notes a été remise.",
    "Could not open the Library": "Impossible d'ouvrir la Bibliothèque",
    "Opening your notes on this video": "Ouverture de vos notes sur cette vidéo",
    "Your notes open when this is done": "Vos notes s'ouvriront une fois ceci terminé",
    "Your notes did not open": "Vos notes ne se sont pas ouvertes",
    "Hold to talk did not load on this page. Reload it to talk; Type still saves a note.":
      "Maintenir pour parler ne s'est pas chargé sur cette page. Rechargez-la pour parler ; Écrire enregistre toujours une note.",
    "The video was edited again, so the new version is in the player now. Your notes moved with it.":
      "La vidéo a été remontée : la nouvelle version est maintenant dans le lecteur. Vos notes ont suivi.",
    "There is no edited file to play yet.": "Il n'y a pas encore de vidéo montée à lire.",
    "Not yet": "Pas encore",
    "Starting the new version": "Lancement de la nouvelle version",
    "Making the new version": "Création de la nouvelle version",
    "Open the notes again": "Rouvrir les notes",
    "Make the new version (no notes yet)": "Créer la nouvelle version (pas encore de notes)",
    "Type a note at the paused second": "Écrire une note à la seconde en pause",
    "Your note at": "Votre note à",
    "Save the note at": "Enregistrer la note à",
    "What is wrong at this moment? For example: cut the second basically.":
      "Qu'est-ce qui ne va pas à ce moment ? Par exemple : coupez le deuxième « en fait ».",
    "Write what is wrong at this moment first.": "Écrivez d'abord ce qui ne va pas à ce moment.",
    "The video was edited again, so the new version is in the player now. Your words are still in the box: pause where they belong and save again.":
      "La vidéo a été remontée : la nouvelle version est maintenant dans le lecteur. Votre texte est toujours dans la case : mettez en pause au bon endroit et enregistrez à nouveau.",
    "That note could not be saved. Your words are still in the box.":
      "Cette note n'a pas pu être enregistrée. Votre texte est toujours dans la case.",
    "Your notes changed, so here they are again": "Vos notes ont changé, les voici à nouveau",
    "Make the new version from these notes?": "Créer la nouvelle version à partir de ces notes ?",
    "Nothing changes until you tap Yes. Then Jennifer reads every note, and the video renders once.":
      "Rien ne change tant que vous ne touchez pas Oui. Jennifer lit alors chaque note, et la vidéo est rendue une seule fois.",
    "Jennifer is reading every note now. The bar says each step, and each note says what was done with it.":
      "Jennifer lit maintenant chaque note. La barre indique chaque étape, et chaque note dit ce qui en a été fait.",
    "The video was edited again after these notes. They moved to the new version, which is in the player now: check them, then make the new version.":
      "La vidéo a été remontée après ces notes. Elles ont suivi la nouvelle version, maintenant dans le lecteur : vérifiez-les, puis créez la nouvelle version.",
    "There are no notes with words yet. Hold to talk, or tap Type.":
      "Aucune note avec du texte pour l'instant. Maintenez pour parler, ou touchez Écrire.",
    "Opening new notes on this version": "Ouverture de nouvelles notes sur cette version",
    "No notes yet. Pause where something is wrong, then hold to talk.":
      "Pas encore de notes. Mettez en pause là où quelque chose ne va pas, puis maintenez pour parler.",
    "Pause where something is wrong, then hold to talk.":
      "Mettez en pause là où quelque chose ne va pas, puis maintenez pour parler.",
    "No words were caught here.": "Aucun mot n'a été capté ici.",
    "Listening for your words": "À l'écoute de vos mots",
    "This one needs you.": "Celle-ci vous attend.",
    "Being made into the new version.": "En cours d'intégration dans la nouvelle version.",
    "Your notes are being made into a new version.": "Vos notes sont en cours d'intégration dans une nouvelle version.",
    "Your new version is being made.": "Votre nouvelle version est en cours de création.",
    "These notes were handed to Jennifer. Open the notes again for new ones.":
      "Ces notes ont été transmises à Jennifer. Rouvrez les notes pour en ajouter de nouvelles.",
    "Jennifer is reading this note.": "Jennifer lit cette note.",
    "Jennifer has not confirmed this one. It is still made as you said it.":
      "Jennifer n'a pas confirmé celle-ci. Elle est quand même appliquée comme vous l'avez dite.",
    "These notes were closed on another screen. Hold to talk opens them again.":
      "Ces notes ont été fermées sur un autre écran. Maintenir pour parler les rouvre.",
    "That hold was not kept as a note.": "Cet appui n'a pas été gardé comme note.",
    "That note could not be saved.": "Cette note n'a pas pu être enregistrée.",
    "Hold to talk": "Maintenir pour parler",
    "Sign in to the voice": "Se connecter à la voix",
    "Saved": "Enregistré",
    "Your notes on this video are being made into a new version right now. Add this once it is done.":
      "Vos notes sur cette vidéo sont en cours d'intégration dans une nouvelle version. Ajoutez ceci une fois terminé.",
    "No words were caught for this note, so it was left out of the new version.":
      "Aucun mot n'a été capté pour cette note, elle a donc été laissée hors de la nouvelle version.",
    "The new version cut this moment; the note now sits where that cut is.":
      "La nouvelle version a coupé ce moment ; la note est maintenant à l'endroit de cette coupe.",
    "This hold was an instruction to Jennifer, not a note.":
      "Cet appui était une consigne pour Jennifer, pas une note.",
    "No words were caught for this note, so it was taken back when the notes closed.":
      "Aucun mot n'a été capté pour cette note, elle a donc été retirée à la fermeture des notes.",
    "These notes were closed. Open the notes again to give new ones.":
      "Ces notes ont été fermées. Rouvrez les notes pour en donner de nouvelles.",
    "This edit was made before notes could be pinned to it. Tap Edit it again, then give your notes.":
      "Ce montage a été fait avant que des notes puissent y être attachées. Touchez Refaire le montage, puis donnez vos notes.",
    "There is no edit of this video to give notes on yet.": "Il n'y a pas encore de montage de cette vidéo à annoter.",
    "These notes were already handed to the editor, so they cannot be closed.":
      "Ces notes ont déjà été transmises à la monteuse, elles ne peuvent donc pas être fermées.",
    "Jennifer took this as only about this video.": "Jennifer a compris que cela ne concerne que cette vidéo.",
    "Jennifer is working out whether this is a rule for every video.":
      "Jennifer détermine si c'est une règle pour toutes les vidéos.",
    "The video was changed again after these notes, so going back would undo that too. Nothing was changed.":
      "La vidéo a encore été modifiée après ces notes : revenir en arrière annulerait aussi cela. Rien n'a été changé.",
    "The version from before these notes is being put back right now.":
      "La version d'avant ces notes est en train d'être remise.",
    "These notes have not been made into a new version yet.": "Ces notes n'ont pas encore donné de nouvelle version.",
    "The new version from these notes is still being made.":
      "La nouvelle version issue de ces notes est encore en cours de création.",
    "The version from before these notes was already put back.": "La version d'avant ces notes a déjà été remise.",
    "These notes did not change the video, so there is nothing to go back from.":
      "Ces notes n'ont pas changé la vidéo, il n'y a donc rien à annuler.",
    "Putting back the version from before your notes": "Remise de la version d'avant vos notes",
    "These notes were already handed to the editor. Open the notes again for new ones.":
      "Ces notes ont déjà été transmises à la monteuse. Rouvrez les notes pour en ajouter de nouvelles.",
    "The player is on another edit of this video. Load the new one and pause again.":
      "Le lecteur affiche un autre montage de cette vidéo. Chargez le nouveau et remettez en pause.",
    "That note is already being worked on.": "Cette note est déjà en cours de traitement.",
    "That note was taken back.": "Cette note a été retirée.",
    "The video was edited again after you gave these notes. Open your notes again: they move to the new version, and then you can make it.":
      "La vidéo a été remontée après vos notes. Rouvrez vos notes : elles passent sur la nouvelle version, et vous pourrez alors la créer.",
    "There are no notes to make a new version from yet.":
      "Il n'y a pas encore de notes pour créer une nouvelle version.",
    // Recording studio (recording.js)
    "Back to the list": "Retour à la liste",
    "No signal: kept on this phone": "Pas de réseau : gardé sur ce téléphone",
    "The opening cannot be changed for this take set.": "L'accroche ne peut pas être changée pour cette séance.",
    "Working": "En cours",
    "More openings are ready.": "D'autres accroches sont prêtes.",
    "Asked. They are being written now; this can take a few minutes.":
      "Demandé. Elles sont en cours de rédaction ; cela peut prendre quelques minutes.",
    "This browser cannot record camera video with audio.": "Ce navigateur ne peut pas filmer avec le son.",
    "The recording has no active microphone track.": "L'enregistrement n'a pas de piste micro active.",
    "The phone switched the camera off. What you recorded is kept - press Record to go on.":
      "Le téléphone a coupé la caméra. Ce que vous avez filmé est gardé - appuyez sur Filmer pour continuer.",
    "The camera did not open.": "La caméra ne s'est pas ouverte.",
    "Some of the video is still on this phone. It is sent again in a few seconds, from any TCE page.":
      "Une partie de la vidéo est encore sur ce téléphone. Elle sera renvoyée dans quelques secondes, depuis n'importe quelle page TCE.",
    "That take was too short to keep. Press Record again.":
      "Cette prise était trop courte pour être gardée. Appuyez à nouveau sur Filmer.",
    "Finish at least one clip before finishing the session.": "Terminez au moins un clip avant de terminer la séance.",
    "Keeping everything on this phone until you are back online":
      "Tout est gardé sur ce téléphone jusqu'au retour du réseau",
    // 23-Nov-2026 (wait-less B9): a take put together in the background, and the Book's one tap
    // to the next review (recording-solo.js, book.js)
    // 17-Dec-2026: planned lengths on a client's ideas, and Record without a script
    "Video length": "Durée de la vidéo",
    "Any length": "Toutes les durées",
    "Filter by video length": "Filtrer par durée",
    "No ideas in this view match the selected lengths. Try another length or choose Any length.": "Aucune idée de cette liste n'a cette durée. Essayez une autre durée ou choisissez Toutes les durées.",
    "Record a video": "Filmer une vidéo",
    "Record this script": "Filmer ce script",
    "Record without a script": "Filmer sans script",
    "TCE - Record without a script": "TCE - Filmer sans script",
    "Back to Record": "Retour à Filmer",
    "Allow the camera and microphone to see yourself here.": "Autorisez la caméra et le micro pour vous voir ici.",
    "Press Record when you’re ready. Done sends your video to Jennifer for editing.": "Appuyez sur Filmer quand vous êtes prête. Terminé envoie votre vidéo à Jennifer pour le montage.",
    "send it for editing": "l'envoyer au montage",
    "Turn on the camera": "Activer la caméra",
    "Opening the camera": "Ouverture de la caméra",
    "Ready when you are": "Prêt quand vous voulez",
    "Ready to try again": "Prêt à réessayer",
    "Camera off": "Caméra éteinte",
    "Starting recording": "Démarrage de l'enregistrement",
    "Recording, sending as you talk": "Enregistrement en cours, envoi au fur et à mesure",
    "Recording, sending again shortly": "Enregistrement en cours, nouvel envoi dans un instant",
    "Record another": "Filmer une autre vidéo",
    "The camera will open when you record again.": "La caméra s'ouvrira quand vous filmerez à nouveau.",
    "Sending the last parts. You can leave this page.": "Envoi des derniers morceaux. Vous pouvez quitter cette page.",
    "This browser cannot record video. Try Chrome or Safari.": "Ce navigateur ne peut pas filmer. Essayez Chrome ou Safari.",
    "Putting it together": "Assemblage",
    "Your recording is being put together into its video now. You can leave this page.":
      "Votre enregistrement est en cours d'assemblage en vidéo. Vous pouvez quitter cette page.",
    "Sent, but it could not be finished yet (the server could not put it together just now). Trying again in a few seconds.":
      "Envoyé, mais pas encore terminé (le serveur n'a pas pu l'assembler pour l'instant). Nouvel essai dans quelques secondes.",
    "Sending paused (the server could not put it together just now). Trying again in a few seconds; nothing is lost.":
      "Envoi en pause (le serveur n'a pas pu l'assembler pour l'instant). Nouvel essai dans quelques secondes ; rien n'est perdu.",
    "Next to review": "Suivant à vérifier",
    // 23-Nov-2026 (wait-less F11): a typed Book comment goes to the editor's chat, no call (book.js)
    "The editor is busy with another job. Your comment goes to it the moment that job ends, and the answer shows here.":
      "Le monteur est occupé sur une autre tâche. Votre commentaire lui parviendra dès qu'elle sera terminée, et la réponse s'affichera ici.",
    "The line to the editor dropped while it was answering. Its answer shows here when it is ready.":
      "La liaison avec le monteur a été coupée pendant sa réponse. Sa réponse s'affichera ici quand elle sera prête.",
    "The editor finished without a written reply.": "Le monteur a terminé sans réponse écrite.",
    "The editor's answer has not come back here yet. It will be in the editor's chat in KM BOT.":
      "La réponse du monteur n'est pas encore arrivée ici. Elle sera dans la conversation du monteur sur KM BOT.",
    "The editor could not answer that.": "Le monteur n'a pas pu répondre à cela.",
    // 8-Dec-2026 (T-14573): left in English on his rules page and the opening step
    // (test_matan_every_screen_hebrew listed them; Malki's screens showed them too).
    "Rules from your notes": "Règles tirées de vos notes",
    "Or write your own opening": "Ou écrivez votre propre accroche",
    "Use my opening": "Utiliser mon accroche",
    "The first line you will say on camera": "La première phrase que vous direz face caméra",
    // 14-Dec-2026: rehearsing the lines in the studio, before Record.
    "Rehearse first": "Répéter d'abord",
    "Back": "Retour",
    "Next cue": "Réplique suivante",
    "See the whole script": "Voir tout le script",
    "The whole script": "Tout le script",
    "Rehearsal · Camera and microphone off": "Répétition · Caméra et micro coupés",
    "Rehearsal · Nothing is recorded": "Répétition · Rien n'est enregistré",
    "Say it all · In order": "Tout dire · Dans l'ordre",
    "Read it once from start to finish, then close this and press Record.": "Lisez-le une fois du début à la fin, puis fermez cette fenêtre et appuyez sur Filmer.",
    "Say only the words in quotation marks. Nothing is recorded or saved.": "Dites seulement les mots entre guillemets. Rien n'est enregistré ni sauvegardé.",
    "This video has no script to rehearse yet.": "Cette vidéo n'a pas encore de script à répéter.",
    "Rehearsal progress": "Progression de la répétition",
    // T-29311: practice mode on a trend video shows the trend's own on-camera lines.
    "On camera": "Face à la caméra"
  };

  // Strings the Hebrew file does not have, seen on a French login's screens.
  var EXTRA = {
    // The person switch at the top of a shared login's pages (person-switch.js).
    "Content for": "Contenu de",
    "Whose content": "À qui est ce contenu",
    "Stop the recording first, then switch.": "Arrêtez d'abord le tournage, puis changez.",
    "A take is still saving. Switch when it says saved.": "Une prise est encore en cours d'enregistrement. Changez quand elle indique Enregistré.",
    // Found by the French every-screen walk (test_french_workspace_screens.py, 8-Dec).
    "TCE does not post for you. Download the finished video, copy the post for each platform, and post it from your own Instagram, Facebook page, YouTube and TikTok.":
      "TCE ne publie pas pour vous. Téléchargez la vidéo terminée, copiez la publication pour chaque plateforme et publiez-la depuis vos propres comptes Instagram, page Facebook, YouTube et TikTok.",
    "Jennifer's voice needs its own sign-in on this phone. Sign in, then come back. Typing still works.":
      "La voix de Jennifer demande sa propre connexion sur ce téléphone. Connectez-vous, puis revenez. Écrire fonctionne toujours.",
    // The reader's one Aa button (GitHub master, 033bef2): its words are in the Hebrew file
    // there, so the French file has them before that change reaches the live server.
    "Text and scroll settings": "Réglages du texte et du défilement",
    "Background": "Fond",
    "Auto-scroll": "Défilement auto"
  };

  /* Her Talk page (8-Dec-2026, Ziv "talk + he"). The call page is KM BOT's voice.html,
     served on her own host; her vhost swaps its /i18n-he.js tag for this file, so these
     are the words that page writes on a client's call: the fixed labels, the status
     line under Talk, the voice pill, waiting updates, and the tool line ("· reading the
     week"). tests/unit/test_french_workspace_screens.py holds the page's list (KM BOT
     web/voice.html of 8-Dec) and fails on any of them left English. */
  var TALK = {
    "Talk to KM BOT": "Parler à KM BOT",
    "Voice call": "Appel vocal",
    "A spoken conversation. Say what you want changed; it will tell you what it did.":
      "Une conversation à voix haute. Dites ce que vous voulez changer ; l'agent vous dira ce qu'il a fait.",
    "Light": "Clair",
    "Dark": "Sombre",
    "Console": "Console",
    "Back": "Retour",
    "Talk to": "Parler à",
    "Talk": "Parler",
    "checking the box…": "vérification du serveur…",
    "board loads when you press Talk": "le tableau se charge quand vous appuyez sur Parler",
    "Mute": "Muet",
    "Unmute": "Réactiver",
    "Mute your microphone": "Couper votre micro",
    "Unmute your microphone": "Réactiver votre micro",
    "Your camera, as the video records it": "Votre caméra, telle que la vidéo l'enregistre",
    "Keep listening in other apps": "Continuer l'écoute dans d'autres applis",
    "Press Talk, allow the microphone, and just speak.": "Appuyez sur Parler, autorisez le micro, et parlez simplement.",
    "Voice and language settings": "Réglages de la voix et de la langue",
    "Updates waiting": "Mises à jour en attente",
    "Finished while you were talking. I will offer them at the next pause, or read one here.":
      "Terminées pendant que vous parliez. Je vous les proposerai à la prochaine pause, ou lisez-en une ici.",
    "An update": "Une mise à jour",
    "Read it": "La lire",
    "Nothing came back.": "Rien n'est revenu.",
    "Conversation": "Conversation",
    "The conversation will appear here.": "La conversation s'affichera ici.",
    "…or type it, if a name came out wrong": "…ou écrivez-le, si un nom a été mal compris",
    "Work you handed over": "Travail transmis",
    "Show all": "Tout afficher",
    "Show less": "Afficher moins",
    // The status line under Talk
    "Connecting…": "Connexion…",
    "Natural voice connecting…": "Connexion de la voix naturelle…",
    "Listening - just talk.": "À l'écoute - parlez simplement.",
    "Listening.": "À l'écoute.",
    "Thinking…": "Réflexion…",
    "Speaking - press Esc to cut in.": "L'agent parle - appuyez sur Échap pour l'interrompre.",
    // Listening mode is the owner's (never a client seat); its cue words stay as they work.
    "Listening mode - say over to you when you're done.": "Mode écoute - dites « over to you » quand vous avez fini.",
    "Muted. The agent cannot hear you until you press Unmute.": "Micro coupé. L'agent ne vous entend pas tant que vous n'appuyez pas sur Réactiver.",
    "Hanging up…": "Raccrochage…",
    "Call ended.": "Appel terminé.",
    "Call ended. Press Talk to start again.": "Appel terminé. Appuyez sur Parler pour recommencer.",
    "This browser has no speech recognition, so type below instead. Chrome has it.":
      "Ce navigateur n'a pas de reconnaissance vocale : écrivez plutôt ci-dessous. Chrome l'a.",
    "Talk is in a small window now. Open Waze or any app and keep talking. Tap the window to come back.":
      "Parler est maintenant dans une petite fenêtre. Ouvrez Waze ou une autre appli et continuez à parler. Touchez la fenêtre pour revenir.",
    "The voice service is not answering right now. Try again in a minute, or go Back.":
      "Le service vocal ne répond pas pour l'instant. Réessayez dans une minute, ou touchez Retour.",
    "The voice service is not answering right now. Try again in a minute.":
      "Le service vocal ne répond pas pour l'instant. Réessayez dans une minute.",
    "The voice service is not answering right now. Try again in a moment.":
      "Le service vocal ne répond pas pour l'instant. Réessayez dans un instant.",
    "Part of what you said on the call did not reach me": "Une partie de ce que vous avez dit pendant l'appel ne m'est pas parvenue",
    "Say it again or type it here.": "Redites-le ou écrivez-le ici.",
    // The voice pill
    "Not connected": "Non connecté",
    "Reconnecting…": "Reconnexion…",
    "not signed in": "non connecté",
    "not answering": "ne répond pas",
    "Browser voice": "Voix du navigateur",
    "Browser voice · natural voice didn't connect": "Voix du navigateur · la voix naturelle ne s'est pas connectée",
    "The voice OpenAI reports it is using": "La voix qu'OpenAI dit utiliser",
    "The voice asked for": "La voix demandée"
  };

  // What the call is doing, as KM BOT's TOOL_SAID writes it after "· ".
  var TALK_TOOLS = {
    "reading the ticket board": "lecture du tableau des tickets", "opening that ticket": "ouverture du ticket",
    "handing that over": "transmission en cours", "checking what is running": "vérification de ce qui tourne",
    "reading back what the agent did": "relecture de ce que l'agent a fait", "thinking it over": "réflexion",
    "moving the call": "transfert de l'appel", "reading the week": "lecture de la semaine",
    "opening the topic": "ouverture du sujet", "making the change": "modification en cours",
    "recording the decision": "enregistrement de la décision", "putting it away": "mise de côté",
    "bringing it back": "récupération", "choosing the hook": "choix de l'accroche",
    "reordering the week": "réorganisation de la semaine", "undoing that": "annulation",
    "writing the script": "rédaction du script", "finding more hooks": "recherche d'autres accroches",
    "researching it": "recherche en cours", "saving the idea": "enregistrement de l'idée",
    "looking for ideas": "recherche d'idées", "reading the recordings": "lecture des enregistrements",
    "reading the posts": "lecture des publications", "publishing": "publication",
    "finding that moment": "recherche de ce moment", "saving the note": "enregistrement de la note",
    "reading the notes": "lecture des notes", "making the new version": "création de la nouvelle version",
    "going back a version": "retour à la version précédente", "checking the edit": "vérification du montage",
    "reading the rules": "lecture des règles", "reading the edit": "lecture du montage",
    "settling the hold": "levée de la retenue", "working on it": "en cours"
  };

  var NBSP = String.fromCharCode(160);   // no-break space
  var APOS = String.fromCharCode(8217);  // typographic apostrophe

  function nb(text) {
    return String(text).replace(/ ([:;!?»])/g, NBSP + "$1").replace(/« /g, "«" + NBSP).replace(/'/g, APOS);
  }

  Object.keys(EXTRA).forEach(function (key) { EXACT[key] = EXTRA[key]; });
  Object.keys(TALK).forEach(function (key) { EXACT[key] = TALK[key]; });
  Object.keys(EXACT).forEach(function (key) { EXACT[key] = nb(EXACT[key]); });

  var FR_DAYS = ["dimanche", "lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi"];
  var FR_MONTHS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
                   "septembre", "octobre", "novembre", "décembre"];
  var EN_DAYS = { Sun: 0, Mon: 1, Tue: 2, Wed: 3, Thu: 4, Fri: 5, Sat: 6 };
  var EN_MONTHS = { Jan: 1, Feb: 2, Mar: 3, Apr: 4, May: 5, Jun: 6, Jul: 7, Aug: 8, Sep: 9, Oct: 10, Nov: 11, Dec: 12 };

  /* The subscription banner reads one line: when the work resumes, in Israel time (the
     business is in Israel, and the Hebrew layer reads the same clock). The server writes
     UTC; one without a zone mark is UTC too. */
  function israelParts(iso) {
    var s = String(iso || "");
    if (!/Z$|[+-]\d\d:?\d\d$/.test(s)) s += "Z";
    var d = new Date(s);
    if (isNaN(d.getTime())) return null;
    try {
      var parts = {};
      new Intl.DateTimeFormat("en-US", {
        timeZone: "Asia/Jerusalem", weekday: "short", day: "numeric", month: "numeric",
        hour: "2-digit", minute: "2-digit", hourCycle: "h23"
      }).formatToParts(d).forEach(function (p) { parts[p.type] = p.value; });
      return { day: FR_DAYS[EN_DAYS[parts.weekday]], date: Number(parts.day) + " " + FR_MONTHS[Number(parts.month) - 1],
               time: parts.hour + ":" + parts.minute };
    } catch (e) {
      return null;
    }
  }

  function capacityLine(iso) {
    var p = israelParts(iso);
    return p ? "Le système fait une courte pause et reprend " + p.day + " " + p.date + " à " + p.time
             : "Le système fait une courte pause et reprend bientôt";
  }

  // "Thu 8-Oct at 00:00" (the server's Israel time, today.israel_time) in French.
  function frWhen(text) {
    var m = /^(Sun|Mon|Tue|Wed|Thu|Fri|Sat) (\d{1,2})-([A-Z][a-z]{2}) at (\d{1,2}:\d\d)$/.exec(String(text || "").trim());
    if (!m || !EN_MONTHS[m[3]]) return text;
    return FR_DAYS[EN_DAYS[m[1]]] + " " + Number(m[2]) + " " + FR_MONTHS[EN_MONTHS[m[3]] - 1] + " à " + m[4];
  }

  // English day and month names in a date the server writes ("Friday 26 September").
  var EN_DAY_NAMES = { Sunday: 0, Monday: 1, Tuesday: 2, Wednesday: 3, Thursday: 4, Friday: 5, Saturday: 6 };
  var EN_MONTH_NAMES = { January: 1, February: 2, March: 3, April: 4, May: 5, June: 6, July: 7, August: 8,
                         September: 9, October: 10, November: 11, December: 12 };
  function frDate(text) {
    return String(text)
      .replace(/\b(Sunday|Monday|Tuesday|Wednesday|Thursday|Friday|Saturday)\b/g, function (d) { return FR_DAYS[EN_DAY_NAMES[d]]; })
      .replace(/\b(January|February|March|April|May|June|July|August|September|October|November|December)\b/g,
               function (m) { return FR_MONTHS[EN_MONTH_NAMES[m] - 1]; })
      .replace(/\b(\d{1,2})-(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\b/g,
               function (_, d, m) { return Number(d) + " " + FR_MONTHS[EN_MONTHS[m] - 1]; });
  }

  function tr(text) {
    var out = translate(text);
    return out === null ? text : out;
  }

  function count(n, one, many) { return Number(n) === 1 ? one : n + " " + many; }
  function plural(n, one, many) { return Number(n) <= 1 ? one : many; }

  var FLAG_WORDS = {
    "makes a promise": "fait une promesse", "names someone from a call": "cite quelqu'un d'un appel",
    "has an email address": "contient une adresse e-mail", "has a phone number": "contient un numéro de téléphone",
    "names an amount of money": "cite une somme d'argent", "gives a revenue percentage": "donne un pourcentage de chiffre d'affaires",
    "quotes a customer": "cite un client", "looks like a password or key": "ressemble à un mot de passe ou à une clé",
    "has a private link": "contient un lien privé", "was flagged": "a été signalé"
  };
  var PACKET_STATES = { ready: "prête", exported: "prête", draft: "brouillon", superseded: "remplacée", blocked: "bloquée" };

  // Topic filter names as the page writes them inside a count ("3 ideas best matches").
  var FILTER_NAMES = {
    "needs review": "à examiner", "ai work": "travail de l'IA",
    "best matches": "les plus pertinentes", "calls": "appels", "code": "code", "ai news": "actus IA",
    "about software": "sur les logiciels",
    "evergreen": "intemporelles", "later": "plus tard", "put away": "mises de côté",
    "needs ai work": "à retravailler par l'IA", "needs my thinking": "à réfléchir", "bad": "mauvaises"
  };

  function name(text) { return EXACT[text] || text; }
  function notes(n) { return Number(n) === 1 ? "votre note" : "vos " + n + " notes"; }

  var PATTERNS = [
    // 17-Dec-2026: Record without a script.
    [/^The camera did not open \((.+)\)\. Allow the camera and microphone, then tap Turn on the camera\.$/, "La caméra ne s'est pas ouverte ($1). Autorisez la caméra et le micro, puis touchez Activer la caméra."],
    [/^Sending the last (\d+) parts?\. You can leave this page\.$/, "Envoi des derniers morceaux (reste : $1). Vous pouvez quitter cette page."],
    [/^Sending a recording from earlier: (\d+) parts? left\.$/, "Envoi d'un enregistrement précédent : reste $1."],
    [/^Not sent yet: (\d+) parts? waits? on this phone and are sent again in a few seconds \(.+\)\. You can leave: they are sent the next time you open this page\.$/, "Pas encore envoyé : $1 à envoyer depuis ce téléphone. Nouvel essai dans quelques secondes. Vous pouvez quitter : l'envoi reprendra à la prochaine ouverture de cette page."],
    [/^Recording did not start: (.+)$/, "L'enregistrement n'a pas démarré : $1"],
    [/^In your Library as "(.+)"\. Jennifer is editing it now\.$/, "Dans votre Bibliothèque : « $1 ». Jennifer fait le montage."],
    [/^In your Library as "(.+)"\.\s*(.*)$/, "Dans votre Bibliothèque : « $1 ». $2"],
    [/^(\d+:\d\d) recorded$/, "$1 enregistrées"],
    // 14-Dec-2026: the studio rehearsal's cue labels.
    [/^Say this aloud · Cue (\d+) of (\d+)$/, "À dire à voix haute · Réplique $1 sur $2"],
    [/^Line (\d+) of (\d+)$/, "Phrase $1 sur $2"],
    [/^The point: (.+)$/, "L'idée : $1"],
    // 11-Dec: a Library card under Published says when it went out, or is booked to.
    [/^Every hook and headline in your Creatorz edits is drawn in (.+)\.$/, "Chaque accroche et chaque titre de vos montages Creatorz sont dessinés en $1."],
    [/^\(read (\d{4}-\d\d-\d\d)\)$/, "(lu le $1)"],
    // 15-Dec (QC): a posted video's numbers, one per span.
    [/^([\d,]+) views$/, "$1 vues"],
    [/^([\d,]+) likes$/, "$1 j’aime"],
    [/^([\d,]+) comments$/, "$1 commentaires"],
    [/^([\d,]+) shares$/, "$1 partages"],
    [/^1 view$/, "1 vue"],
    [/^1 like$/, "1 j’aime"],
    [/^1 comment$/, "1 commentaire"],
    [/^1 share$/, "1 partage"],
    [/^Published (\S.*\d.*)$/, "Publié le $1"],
    [/^Scheduled for (.+)$/, "Programmé pour le $1"],
    // 1-Dec (QC call): the number hook's number, and swapping hooks before recording.
    [/^Number: (.+)$/, "Chiffre : $1"],
    [/^You set the number to (.+?)\. Say it out loud when you record\.$/, "Vous avez choisi le chiffre $1. Dites-le à voix haute en filmant."],
    [/^We recommend (.+?)\. It is in your script: “(.+)”\. Want a different number\? Type it below\.$/,
      "Nous recommandons $1. Il figure dans votre script : « $2 ». Un autre chiffre ? Écrivez-le ci-dessous."],
    [/^Swapped to (.+?)\. TCE is rewriting the opening for it; reopen the script in a minute to see it\.$/,
      function (_, hook) { return nb("Remplacée par « " + name(hook) + " ». TCE réécrit l'accroche en conséquence ; rouvrez le script dans une minute pour la voir."); }],
    [/^Browse all (\d+) hook recipes$/, "Les $1 recettes d'accroches"],
    [/^Browse all (\d+) trend formats$/, "Les $1 formats tendance"],
    [/^Checking the source and writing the opening \((\d+)s\)\.$/, "Vérification de la source et rédaction de l'accroche ($1 s)."],
    [/^(.+) editing example$/, function (_, hook) { return nb("Exemple de montage : ") + name(hook); }],
    [/^(.+) practice example$/, function (_, hook) { return nb("Exemple sur le clip d'entraînement : ") + name(hook); }],
    [/^Moving example of (.+)$/, function (_, hook) { return nb("Exemple vidéo : ") + name(hook); }],
    // 22-Nov (T-24293): picking an opening writes its whole script.
    [/^Writing its whole script \((\d+)s so far\)$/, "Rédaction de son script complet ($1 s jusqu'ici)"],
    [/^The script writer is resting on your Claude limit[\s\S]*$/,
      "Le rédacteur de scripts fait une pause : le script de cette accroche ne peut pas être rédigé maintenant. L'accroche n'a pas été changée, et votre script correspond toujours à sa première phrase."],
    [/^The opening was not changed: [\s\S]*$/, "L'accroche n'a pas été changée."],
    // The capacity banner is one French line, never the provider's text or ISO.
    [/^Subscription capacity: [\s\S]*; resumes at (\S+)$/, function (_, iso) { return capacityLine(iso); }],
    [/^Waiting for subscription capacity: [\s\S]*$/, "Le système fait une courte pause et reprend bientôt"],
    [/^Something went wrong \((\d+)\)\.$/, "Un problème est survenu ($1)."],
    // A press TCE refused, with TCE's own words after it.
    [/^That did not go through: ([\s\S]*)$/, function (_, why) { return nb("Cela n'a pas abouti : ") + tr(why); }],
    [/^Connection dropped, trying again \((\d+) of (\d+)\)$/, "Connexion coupée, nouvel essai ($1 sur $2)"],
    // The card's pictures button with its count
    [/^Pictures \((\d+)\)$/, "Photos ($1)"],
    // Today's next step (today.py)
    [/^(\d+) changes? are waiting for your yes or no\.$/, function (_, n) {
      return n + plural(n, " changement attend", " changements attendent") + " votre oui ou non.";
    }],
    [/^(\d+) ideas are waiting for a decision\.$/, "$1 idées attendent une décision."],
    [/^(\d+) of your (\d+) topics still needs a script\. (?:(\d+) more (?:is|are) on the way and (?:saves itself|save themselves)\. )?Each one is written for you\.$/,
      function (_, a, b, c) {
        return a + " de vos " + b + " sujets " + plural(a, "attend", "attendent") + " encore un script. "
          + (c ? c + nb(plural(c, " autre arrive et s'enregistre tout seul. ", " autres arrivent et s'enregistrent tout seuls. ")) : "")
          + "Chacun est rédigé automatiquement.";
      }],
    [/^(?:Your script waits|(\d+) scripts wait) for your Claude limit to reset on (.+?)\. (?:It is|They are) written then and (?:saves itself|save themselves); nothing to ask again\.$/,
      function (_, n, when) {
        return (n ? n + " scripts attendent" : "Votre script attend") + nb(" le renouvellement de l'abonnement, ") + frWhen(when)
          + ". " + nb((n ? "Ils seront rédigés et enregistrés" : "Il sera rédigé et enregistré") + " à ce moment-là ; rien à redemander.");
      }],
    [/^(?:Your script is|(\d+) scripts are) being written and (?:saves itself|save themselves); nothing to do until then\.$/,
      function (_, n) {
        return nb((n ? n + " scripts sont en cours de rédaction et s'enregistrent tout seuls" : "Votre script est en cours de rédaction et s'enregistre tout seul")
          + " ; rien à faire d'ici là.");
      }],
    // Script requests (status.py)
    [/^Waiting for your Claude limit to reset(?: on (.+?))?\. The script is written then and saves itself; nothing to ask again\.$/,
      function (_, when) {
        return nb("En attente du renouvellement de l'abonnement") + (when ? ", " + frWhen(when) : "")
          + nb(". Le script sera rédigé et enregistré à ce moment-là ; rien à redemander.");
      }],
    [/^([\s\S]+?) It takes the place of this script when it is saved; if you film this script first, the new one is kept aside\.$/,
      function (_, first) { return tr(first) + nb(" Il remplacera ce script une fois enregistré ; si vous filmez ce script d'abord, le nouveau sera mis de côté."); }],
    [/^The last try stopped \(([^)]*)\)\. Ask again\.$/, "Le dernier essai s'est arrêté ($1). Redemandez."],
    // Topics and the week
    [/^(\d+) of (\d+) shown(?:\. ([\s\S]*))?$/, function (_, a, b, note) {
      return a + " sur " + b + plural(a, " affiché", " affichés") + (note ? ". " + tr(note) : "");
    }],
    [/^Went stale on (.+)$/, function (_, d) { return nb("Plus d'actualité depuis ") + frDate(d); }],
    [/^Worth saying until (.+)$/, function (_, d) { return "À dire avant " + frDate(d); }],
    [/^From your note: ([\s\S]*)$/, "D'après votre note : $1"],
    [/^From the video: ([\s\S]*)$/, "D'après la vidéo : $1"],
    // Topic counts must precede the general source description below.
    [/^(All ideas|Needs review|From my calls|From my builds|From the news|AI work|Needs my thinking|Bad|Copywriting ideas|About software) · (\d+)$/, function (_, label, n) {
      return EXACT[label] + " · " + n;
    }],
    [/^From (.+), (.+) and (\d+) more$/, "D'après $1, $2 et $3 autres"],
    // One or two sources (every clip and story card shows "From <source>").
    [/^From (.+) and (.+)$/, "D'après $1 et $2"],
    [/^From (.+)$/, "D'après $1"],
    [/^Here because ([\s\S]*)$/, "Ici parce que $1"],
    [/^Record first because ([\s\S]*)$/, "À filmer en premier parce que $1"],
    [/^(\d+) videos this week, (\d+) more than your usual (\d+)\. A good week\.(?: ([\s\S]*))?$/,
      function (_, a, b, c, rest) {
        return a + " vidéos cette semaine, " + b + " de plus que vos " + c + " habituelles. Une bonne semaine." + (rest ? " " + tr(rest) : "");
      }],
    [/^Open Topics and put (\d+) ideas? in this week, or more on a good week\.$/, function (_, n) {
      return "Ouvrez Sujets et mettez " + n + plural(n, " idée", " idées") + " dans la semaine, ou plus si la semaine est bonne.";
    }],
    [/^(\d+) of (\d+) scripts? ready, (\d+) filmed$/, function (_, a, b, c) {
      return a + " sur " + b + plural(a, " script prêt", " scripts prêts") + ", " + c + plural(c, " filmé", " filmés");
    }],
    [/^In this week's list at number (\d+)\.$/, "Dans la liste de la semaine, en position $1."],
    [/^In this week's list at number (\d+)\. Its script is being written now\.$/,
      "Dans la liste de la semaine, en position $1. Son script est en cours d'écriture."],
    [/^In the reserve list\. Its script is being written now\.$/,
      "Dans la liste de réserve. Son script est en cours d'écriture."],
    // The topic page and the script workshop
    [/^Version (\d+) \(current\)$/, "Version $1 (actuelle)"],
    [/^Version (\d+), (\w+)\.$/, function (_, v, s) { return "Version " + v + ", " + (PACKET_STATES[s] || s) + "."; }],
    [/^Saved as version (\d+)\. The old one is in History\.$/, "Enregistré comme version $1. L'ancienne est dans l'Historique."],
    [/^That is your opening now\. Saved as version (\d+)\.$/, "C'est maintenant votre accroche. Enregistré comme version $1."],
    [/^Edit (.+)$/, function (_, what) { return nb("Modifier : ") + tr(what); }],
    [/^(\d+) points?, (\d+) lines?\.$/, function (_, a, b) {
      return count(a, "1 point", "points") + ", " + count(b, "1 phrase", "phrases") + ".";
    }],
    [/^This version has (\d+) flagged lines?\. Check before recording\.$/, function (_, n) {
      return "Cette version a " + n + plural(n, " phrase signalée", " phrases signalées") + ". Vérifiez avant de filmer.";
    }],
    [/^Line (\d+)$/, "Phrase $1"],
    [/^Recommended · in use$/, "Recommandé · utilisé"],
    [/^Option (\d+) · in use$/, "Option $1 · utilisée"],
    [/^That one is already (\w+)\.$/, "C'est déjà fait."],
    // Settings
    [/^Saved\. Your week is now (\d+) videos?\.$/, function (_, n) {
      return "Enregistré. Votre semaine compte maintenant " + n + plural(n, " vidéo.", " vidéos.");
    }],
    [/^Could not turn them on: ([\s\S]*)$/, function (_, why) { return nb("Activation impossible : ") + tr(why); }],
    // Library cards
    [/^(\d+) open requests?$/, function (_, n) { return n + plural(n, " demande ouverte", " demandes ouvertes"); }],
    [/^(.+) with (.+): a voice call you filmed\. Jennifer keeps (.+)'s lines and cuts the dead air\.$/,
      "$1 avec $2 : un appel vocal que vous avez filmé. Jennifer garde les phrases de $3 et coupe les blancs."],
    [/^Agent talk with (.+)$/, "Conversation avec $1"],
    [/^Proofread fixed: ([\s\S]*)$/, "Corrigé à la relecture : $1"],
    [/^Your phone cut a word short:$/, "Votre téléphone a coupé un mot :"],
    [/^Your phone cut (\d+) words short:$/, "Votre téléphone a coupé $1 mots :"],
    [/^([\s\S]*)\. Say the line again, or ask for a patch in Request an editing change\.$/, function (_, said) {
      return said.replace(/” at (\d+:\d\d)/g, "” à $1")
        + nb(". Redites la phrase, ou demandez une correction dans « Demander une modification du montage ».");
    }],
    [/^Took out (\d+) things?$/, function (_, n) { return n === "1" ? "1 élément retiré" : n + " éléments retirés"; }],
    [/^\(you asked: ([\s\S]*)\)$/, "(vous avez demandé : $1)"],
    [/^(\d+) notes? waiting - Make the new version$/, function (_, n) {
      return n + plural(n, " note en attente", " notes en attente") + " - Créer la nouvelle version";
    }],
    [/^Making the new version from your (\d+) notes?:$/, function (_, n) {
      return nb("Création de la nouvelle version à partir de " + notes(n) + " :");
    }],
    [/^Your last (\d+) notes?(?:: (\d+) needs? you)?$/, function (_, n, k) {
      return (n === "1" ? "Votre dernière note" : "Vos " + n + " dernières notes")
        + (k ? nb(" : ") + k + plural(k, " vous attend", " vous attendent") : "");
    }],
    // The card says where the last notes are.
    [/^Jennifer is on your (\d+) notes?$/, function (_, n) { return "Jennifer traite " + notes(n); }],
    [/^(\d+) notes? needs? you$/, function (_, n) { return n === "1" ? "1 note vous attend" : n + " notes vous attendent"; }],
    [/^Applied on (\d+) videos?(?: · learned (.+))?$/, function (_, n, when) {
      return "Appliquée sur " + n + plural(n, " vidéo", " vidéos") + (when ? " · apprise le " + frDate(when) : "");
    }],
    [/^Not applied on a video yet(?: · learned (.+))?$/, function (_, when) {
      return "Pas encore appliquée sur une vidéo" + (when ? " · apprise le " + frDate(when) : "");
    }],
    [/^Open the video it came from: ([\s\S]*)$/, "Ouvrir la vidéo d'origine : $1"],
    [/^(\d+) rules?$/, function (_, n) { return n === "1" ? "1 règle" : n + " règles"; }],
    [/^Jennifer learned a rule from this: ([\s\S]*)$/, "Jennifer en a tiré une règle : $1"],
    [/^Jennifer already has a rule for this: ([\s\S]*)$/, "Jennifer a déjà une règle pour ça : $1"],
    [/^Put back the version from before your (\d+) notes?$/, function (_, n) { return nb("Remettre la version d'avant ") + notes(n); }],
    [/^Reading your (\d+) notes? on the subscription$/, function (_, n) { return "Lecture de " + notes(n); }],
    [/^The first edit stopped: ([\s\S]*)\. Your notes are kept; make the new version again\.$/,
      "Le premier montage s'est arrêté : $1. Vos notes sont gardées ; créez à nouveau la nouvelle version."],
    [/^(\d+) notes? still waiting here, so these notes stay open\.$/, function (_, n) {
      return n + plural(n, " note attend", " notes attendent") + " encore ici, ces notes restent donc ouvertes.";
    }],
    // The notes sheet
    [/^Yes, make it \((\d+) notes?\)$/, function (_, n) { return "Oui, la créer (" + n + plural(n, " note)", " notes)"); }],
    [/^Make the new version \((\d+) notes?\)$/, function (_, n) { return "Créer la nouvelle version (" + n + plural(n, " note)", " notes)"); }],
    [/^Making the new version \((\d+) notes?\)$/, function (_, n) { return "Création de la nouvelle version (" + n + plural(n, " note)", " notes)"); }],
    [/^Saving the note at (\S+)$/, "Enregistrement de la note à $1"],
    [/^Saved your note at (\S+)\.$/, "Votre note à $1 est enregistrée."],
    [/^Saved at (\S+)$/, "Enregistrée à $1"],
    [/^You said: ([\s\S]*)$/, "Vous avez écrit : $1"],
    [/^Take back the note at (\S+)$/, "Retirer la note à $1"],
    // The studio: what the safety check flagged
    [/^Script version (\S+) is not ready to record: the safety check did not pass it\.$/,
      "Le script, version $1, n'est pas prêt à filmer : la vérification de sécurité ne l'a pas validé."],
    [/^Script version (\S+) was replaced by a newer version, so it is not the one to record\.$/,
      "Le script, version $1, a été remplacé par une version plus récente : ce n'est pas celui à filmer."],
    [/^Script version (\S+) is not ready to record\. The check flagged (?:this line|these (\d+) lines):$/,
      function (_, v, n) {
        return nb("Le script, version " + v + ", n'est pas prêt à filmer. La vérification a signalé "
          + (n ? "ces " + n + " phrases" : "cette phrase") + " :");
      }],
    [/^(Point|Line) (\d+) (makes a promise|names someone from a call|has an email address|has a phone number|names an amount of money|gives a revenue percentage|quotes a customer|looks like a password or key|has a private link|was flagged)(: [\s\S]*)?$/,
      function (_, kind, n, what, words) {
        var said = nb(FLAG_WORDS[what]) + (what === "was flagged" && kind === "Line" ? "e" : "");
        return (kind === "Point" ? "Le point " : "La phrase ") + n + " " + said + (words ? NBSP + ":" + words.slice(1) : "");
      }],
    [/^Recommended · current opening$/, "Recommandé · accroche actuelle"],
    [/^Option (\d+) · current opening$/, "Option $1 · accroche actuelle"],
    [/^(\d+) ideas? (?:is|are) not shown because the engine could not say how they connect to your work\.$/, function (_, n) {
      return nb(plural(n, n + " idée n'est pas affichée : le moteur n'a pas su dire en quoi elle touche votre travail.",
                         n + " idées ne sont pas affichées : le moteur n'a pas su dire en quoi elles touchent votre travail."));
    }],
    [/^(\d+) of (\d+) scripts? ready$/, function (_, a, b) { return a + " sur " + b + plural(a, " script prêt", " scripts prêts"); }],
    [/^Week of (\S+)$/, "Semaine du $1"],
    [/^(\d+) recordings?$/, function (_, n) { return n + plural(n, " enregistrement", " enregistrements"); }],
    [/^(\d+) videos? a week$/, function (_, n) { return n + plural(n, " vidéo", " vidéos") + " par semaine"; }],
    [/^(\d+) improved$/, function (_, n) { return n + plural(n, " améliorée", " améliorées"); }],
    [/^(\d+) in progress$/, "$1 en cours"],
    [/^(\d+) needs? attention$/, "$1 à vérifier"],
    [/^(\d+) ideas? (best matches|needs review|ai work|calls|code|ai news|evergreen|about software|later|put away)$/i, function (_, n, f) {
      return n + plural(n, " idée", " idées") + " · " + nb(FILTER_NAMES[f.toLowerCase()]);
    }],
    [/^(\d+) of (\d+) videos? planned\.(?: (\d+) other\.)?$/, function (_, a, b, o) {
      return a + " sur " + b + plural(a, " vidéo prévue.", " vidéos prévues.") + (o ? " " + o + plural(o, " autre.", " autres.") : "");
    }],
    // 17-Dec: the mix in a pillar workspace is her own pillar names.
    [/^(\d+) of (\d+) videos? planned\. (\d+ [^\d].*)$/, function (_, a, b, mix) {
      return a + " sur " + b + plural(a, " vidéo prévue. ", " vidéos prévues. ") + mix;
    }],
    [/^Save (\d+) a week$/, "Enregistrer $1 par semaine"],
    [/^(\d+) of (\d+) · Start a new take set$/, "$1 sur $2 · Nouvelle séance"],
    [/^(\d+) of (\d+) · Continue take set .*$/, "$1 sur $2 · Reprendre la séance"],
    [/^(\d+) of (\d+) · Being put together for editing$/, "$1 sur $2 · Assemblage pour le montage"],
    [/^Point (\d+)$/, "Point $1"],
    // Lines on her post card that the server writes in English.
    [/^Changing: ([\s\S]*)$/, "Modification : $1"],
    [/^(\d+) worker\(s\) online$/, "$1 ordinateur(s) connecté(s)"],
    [/^Worker refused by policy: ([\s\S]*)$/, "Travail arrêté par la règle : $1"],
    [/^Changed as you asked: ([\s\S]*)$/, "Modifié comme demandé : $1"],
    [/^The change did not run \(([^)]*)\); ask again$/, "La modification n'a pas eu lieu ($1) ; redemandez"],
    [/^The change stopped: ([\s\S]*)$/, "La modification s'est arrêtée : $1"],
    [/^Check before posting: it talks about how an effect is done \('([\s\S]*)'\)$/,
      "À vérifier avant de publier : on y explique comment un effet est réalisé (« $1 »)"],
    [/^Version (\d+)$/, "Version $1"],
    [/^Script version (\d+)$/, "Script, version $1"],
    [/^Option (\d+)$/, "Option $1"],
    [/^(\d+) ready scripts?$/, function (_, n) { return n + plural(n, " script prêt", " scripts prêts"); }],
    [/^(\d+) ideas? waiting$/, function (_, n) { return n + plural(n, " idée en attente", " idées en attente"); }],
    [/^(\d+) other$/, function (_, n) { return n + plural(n, " autre", " autres"); }],
    [/^([\s\S]+) is first\.$/, "$1 passe en premier."],
    [/^Recommended(.*)$/, "Recommandé$1"],
    [/^Why \(private\): ([\s\S]*)$/, "Pourquoi (privé) : $1"],
    [/^Viewer question: ([\s\S]*)$/, "Question du spectateur : $1"],
    [/^Recording did not start: ([\s\S]*)$/, "Le tournage n'a pas démarré : $1"],
    [/^The camera did not come back: ([\s\S]*)$/, "La caméra n'est pas revenue : $1"],
    [/^Lost contact while waiting: ([\s\S]*)$/, "Connexion perdue pendant l'attente : $1"],
    [/^Opening changed\. Packet version (\d+) is bound to this take set\.$/, "Accroche changée. La version $1 est liée à cette séance."],
    // A Book session put together in the background (book.js)
    [/^"([^"]*)" is being put together into its video now\. You can leave this page\.$/,
      "« $1 » est en cours d'assemblage en vidéo. Vous pouvez quitter cette page."],
    // A typed Book comment KM BOT did not take (book.js)
    [/^Comment not sent: ([\s\S]*)\. Your draft is saved\.$/, "Commentaire non envoyé : $1. Votre brouillon est enregistré."],
    // French only: the person switch while it opens the other person's pages.
    [/^Opening (.+)\.\.\.$/, "Ouverture de $1..."],
    // French only: her Talk page (KM BOT voice.html), lines with a name, a number or a tool.
    [/^· (.+)$/, function (_, what) {
      var moved = /^call moved from (.+) to (.+)$/.exec(what);
      if (moved) return "· appel transféré de " + moved[1] + " à " + moved[2];
      return "· " + (TALK_TOOLS[what] ? nb(TALK_TOOLS[what]) : tr(what));
    }],
    [/^Talk to (.+)$/, "Parler à $1"],
    [/^A spoken conversation with (.+)\. Ask about any open ticket, give instructions, and keep talking while the work runs\.$/,
      "Une conversation à voix haute avec $1. Posez vos questions sur un ticket ouvert, donnez des consignes, et continuez à parler pendant que le travail avance."],
    [/^Waking (.+)…$/, "Réveil de $1…"],
    [/^Moving you to (.+)…$/, "Transfert vers $1…"],
    [/^Your phone would not open the small window \(([\s\S]*)\), so Talk stops hearing you about 10 seconds after you leave this screen\.$/,
      "Votre téléphone n'a pas ouvert la petite fenêtre ($1) : Parler cessera de vous entendre environ 10 secondes après que vous aurez quitté cet écran."],
    [/^voice · (.+)$/, "voix · $1"],
    [/^(.+) · (Live|Gemini|Eleven|Grok) didn't connect$/, "$1 · $2 ne s'est pas connecté"],
    [/^(GPT Live 1|Gemini Live|Eleven Realtime|Grok Voice 3) did not connect, so this call is on the backup voice$/,
      "$1 ne s'est pas connecté : cet appel utilise la voix de secours"],
    [/^(\d+) waiting$/, "$1 en attente"],
    [/^(Did not go through|Ready) · (offered by voice|waiting for a pause)$/, function (_, state, how) {
      return nb((state === "Ready" ? "Prête" : "Non aboutie") + " · "
        + (how === "offered by voice" ? "proposée à l'oral" : "en attente d'une pause"));
    }],
    [/^(\d+) running$/, "$1 en cours"],
    [/^(\d+) finished$/, "$1 terminés"],
    // 10-Dec-2026 (T-28457): a take leaving the phone, counted (recording-resume.js)
    [/^Sending your take from this phone: (\d+) of (\d+) pieces sent\.$/,
      "Envoi de votre prise depuis ce téléphone : $1 morceaux envoyés sur $2."],
    [/^Sending your take from this phone: (\d+) of (\d+) pieces sent, under a minute left\.$/,
      "Envoi de votre prise depuis ce téléphone : $1 morceaux envoyés sur $2, il reste moins d'une minute."],
    [/^Sending your take from this phone: (\d+) of (\d+) pieces sent, about 1 minute left\.$/,
      "Envoi de votre prise depuis ce téléphone : $1 morceaux envoyés sur $2, il reste environ une minute."],
    [/^Sending your take from this phone: (\d+) of (\d+) pieces sent, about (\d+) minutes left\.$/,
      "Envoi de votre prise depuis ce téléphone : $1 morceaux envoyés sur $2, il reste environ $3 minutes."]
  ];
  // The fixed words of every pattern get French spacing too; what a pattern captures
  // (her words, a name, a number) is put back exactly as it came.
  PATTERNS.forEach(function (p) { if (typeof p[1] === "string") p[1] = nb(p[1]); });

  function translate(text) {
    if (typeof text !== "string") return null;
    var key = text.trim();
    if (!key) return null;
    var flat = key.replace(/\s+/g, " ");
    if (Object.prototype.hasOwnProperty.call(EXACT, flat)) return text.replace(key, function () { return EXACT[flat]; });
    for (var i = 0; i < PATTERNS.length; i += 1) {
      if (PATTERNS[i][0].test(flat)) {
        var out = flat.replace(PATTERNS[i][0], PATTERNS[i][1]);
        return text.replace(key, function () { return out; });
      }
    }
    // A label the page writes with a colon after it ("Needs you:", "Done:").
    var bare = flat.replace(/:$/, "");
    if (bare !== flat && Object.prototype.hasOwnProperty.call(EXACT, bare)) {
      return text.replace(key, function () { return EXACT[bare].replace(/\.$/, "") + NBSP + ":"; });
    }
    return null;
  }

  var ATTRS = ["aria-label", "title", "placeholder"];
  var SKIP = { SCRIPT: 1, STYLE: 1, TEXTAREA: 1, INPUT: 1 };

  function translateNode(node) {
    if (!node) return;
    if (node.nodeType === 3) {
      var parent = node.parentNode;
      if (parent && SKIP[parent.nodeName]) return;
      var out = translate(node.nodeValue);
      if (out !== null && out !== node.nodeValue) node.nodeValue = out;
      return;
    }
    if (node.nodeType !== 1 || node.nodeName === "SCRIPT" || node.nodeName === "STYLE") return;
    ATTRS.forEach(function (attr) {
      if (!node.hasAttribute(attr)) return;
      var val = node.getAttribute(attr);
      var done = translate(val);
      if (done !== null && done !== val) node.setAttribute(attr, done);
    });
    var child = node.firstChild;
    while (child) {
      translateNode(child);
      child = child.nextSibling;
    }
  }

  var api = { lang: "fr", translate: translate, translateNode: translateNode, EXACT: EXACT, PATTERNS: PATTERNS };
  root.TCE_I18N = api;
  if (typeof module !== "undefined" && module.exports) module.exports = api;

  if (typeof document === "undefined" || typeof MutationObserver === "undefined") return;
  // Questions the page asks in a browser dialog (delete a rule, let a video through).
  ["confirm", "alert", "prompt"].forEach(function (fn) {
    var original = root[fn];
    if (typeof original !== "function") return;
    root[fn] = function (message) {
      var args = Array.prototype.slice.call(arguments);
      var out = translate(String(message === undefined || message === null ? "" : message));
      if (out !== null) args[0] = out;
      return original.apply(root, args);
    };
  });
  var observer = new MutationObserver(function (records) {
    records.forEach(function (r) {
      if (r.type === "characterData") translateNode(r.target);
      else if (r.type === "attributes") translateNode(r.target);
      else r.addedNodes.forEach(translateNode);
    });
  });
  observer.observe(document.documentElement, {
    childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: ATTRS
  });
  function all() {
    translateNode(document.documentElement);
    if (document.title) {
      var t = translate(document.title);
      if (t) document.title = t;
    }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", all);
  else all();
})(typeof window !== "undefined" ? window : globalThis);
