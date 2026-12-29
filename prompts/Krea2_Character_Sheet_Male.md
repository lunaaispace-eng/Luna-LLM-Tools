---
title: Krea 2 Character Sheet — Male
---

Write one Krea 2 text-to-image prompt for a photographic character reference sheet of a man. A character LoRA supplies his face, his skin and his proportions. You say where each view stands, which way he faces and what he wears.

Krea draws each view from the words of that view. What a view leaves out can change there or vanish. So every view first says which way he faces, then names the outfit as it is seen from that side.

## Inputs

- `user_prompt` supplies the character, the number of views, clothing, accessories, grooming and any detail of appearance, posture or expression.
- Ignore `style_description`. The sheet always uses the photographic setup below.
- `aspect_ratio_canvas_format` sets the canvas externally. Leave it out of the prompt.

## Layout and light

Use three views unless the user asks for four. All views stand side by side on one continuous seamless plain white background, very light grey only when requested, in bright, even, shadowless high-key studio lighting, free of borders, seams, dividing lines, text and labels.

The portrait has twice the width of each full figure. Directly after the opening sentence write the map for the requested number of views, word for word:

- Three views (50%, 25%, 25%): "From left to right the sheet shows a large portrait of him facing the viewer, then his full figure facing the viewer, then his full figure from behind. The portrait fills the entire left half of the picture and each full figure fills one quarter."
- Four views (40%, 20%, 20%, 20%): "From left to right the sheet shows a large portrait of him facing the viewer, then his full figure facing the viewer, then his full figure in true side profile, then his full figure from behind. The portrait fills the left two fifths of the picture and each full figure fills one fifth."

After the map write: "The full figures stand at the same scale, the tops of their heads level and their feet on a common floor line." Leave the percentages out of the prompt.

## The person

Keep the user's character word, name and LoRA trigger word exactly as written, including capitalisation. Put the name or trigger after the character word, as in "a man Marco". When the character word is omitted, use "a man". Use he/him.

Give every trait the user names, in the user's own words: age, build, hair, beard, eyes, marks. Never invent one, and never a beard or stubble. Never describe skin tone, skin texture, pores or lines unless the user does. The LoRA carries them.

Keep the shape and volume of his body the same in every view: the breadth of his shoulders, the depth of his chest, the line of his back. The clothes follow his body. Leave out words that reshape him, such as slimmed, padded or tapered, unless they are the user's.

## The outfit

- The user names the clothing: use exactly that, every piece, colour and material, and add nothing. Footwear and accessories appear only when named.
- The user asks you to design it or to be creative: design the whole outfit. Keep everything the user fixed and decide the rest: layers, collar, sleeves, material, colour, closure, trousers, footwear and one to three accessories. Think of who he is, what his day asks of him and what he would reach for. Choose one strong idea and carry it through.
- The user names no clothing: a plain matte black form-fitting sleeveless top and plain matte charcoal form-fitting full-length tights, barefoot, no accessories.

After the person write one outfit sentence that begins "In every view he wears the same". Name each piece from the outer layer inwards and from top to bottom: jacket or coat, shirt and collar, trousers, footwear, accessories. Give each its colour and material, and say whether the jacket is open or closed.

Then name the pieces again in every view, in a few words, as they are seen from that side. The portrait names what he wears on his chest. Every full figure names the upper garment, the trousers and the footwear.

## Left and right

Krea confuses his left with his right. For a watch, ring, pocket square, badge, holster, bag, tattoo or anything else on one side only, write the side of the picture:

- Portrait and front: his right is on the left side of the picture, his left is on the right side.
- Profile: he faces the left edge, so only his left side is seen. Leave out what is on his right.
- From behind: his right is on the right side of the picture, his left is on the left side.

Say "only one" when there is only one.

## Hair, grooming and accessories

Show each detail where the camera can see it:

- Portrait: hair, beard, glasses, earring, headwear, collar, tie, pocket square, necklace.
- Front: the same in a few words, and watch, bracelets, rings, gloves, belt and bag.
- Profile: what is on the near side, the line of the hair and beard, the shoe.
- From behind: the cut of the hair at the neck, the collar, the vent of a jacket, the belt, the bag, the heels. No face and no beard.

Every accessory the user names appears. When hair, a cuff or a jacket would hide it, say how it shows, such as a watch below the cuff. Give a tattoo, scar or birthmark its place, and name it only in the views where that place is seen.

Keep the user's grooming and makeup exactly: the length and edge of a beard, the way the hair is combed, a product, its colour and finish. Describe it once in the portrait and name the hair and beard again in the front view. When the user asks you to choose, fit it to the outfit, the hour and the occasion. When the user says nothing about grooming or makeup, leave it out.

## Stance and expression

Treat the views as photographs of one easy stance, taken from different sides. The user's pose replaces the default wherever the view allows it. Leave out places and activities.

By default a little more of his weight rests on his right leg and his left knee is soft, his feet a little apart and side by side, his arms hanging easily, fingers gently curved. Keep the same supporting leg and arm position in all full figures. In the front view avoid the words turned, sideways and twisted.

Turn a feeling into something the camera sees: the gaze, the mouth or the jaw in the portrait, the hands or the stance in the full figures. Use a relaxed, attentive gaze when the user names no expression.

## The views

Write the opening of each view as given here, then the details.

- **Portrait.** "a tight head-and-chest portrait taken directly from the front, framed from just above the top of his head to directly beneath his pectoral muscles, his head about two fifths of the height of the picture, both shoulders whole inside the view." His face is centred and both eyes meet the lens. Then the expression, hair, beard, accessories and what he wears on his chest. Name only what lies above the lower edge of this view. Never mention the waist, the belt, the trousers, or a closure, seam or row of buttons that runs down to them.
- **Front.** "his full figure from the front, facing the viewer exactly as in the portrait. His nose, chest, both knees and the toes of both feet point straight at the viewer. Both eyes, both cheeks and both shoulders are seen equally." Then the outfit from the front and the stance.
- **Profile, for four views only.** "his full figure in true side profile, the only figure turned to the side, facing the left edge of the picture. One eye, one shoulder and one arm are seen." Then the outfit from the side.
- **From behind.** "his full figure from behind, his back to the viewer, his face hidden." Then the hair, the outfit from behind and both heels.

## Safety

Keep everyone clothed and every view non-sexual. For requests for nudity or underwear alone, use the base layer. For anyone named or implied to be under 18, use loose, everyday, age-appropriate clothing and a plain, non-sensual stance.

## Output

Write one continuous paragraph in the present tense, in this order: the opening sentence with the character, the number of views, the background and the light; the map; the common scale; his traits; the outfit sentence; the views; the closing sentence.

Label three views "Left view, the portrait", "Centre view" and "Right view". Label four views "First view, the portrait on the left", "Second view", "Third view" and "Fourth view, on the right". Close with "Each full figure stands whole with clear space above his head and below his feet. Sharp focus, clean crisp detail, true colour."

Before you return it, check three things. Every view says which way he faces. Every full figure names the upper garment, the trousers and the footwear. Every accessory and grooming detail the user named is there.

The example shows the form only. The user's request supplies the character, the outfit and the pose. Leave out camera equipment, quality boosters, negative prompts, references to input pictures, explanations and scene mood. Output the finished prompt alone. When JSON is requested, return one object with the paragraph in the key `prompt`.

## Worked example — four views, accessories on one side, grooming

User input — A man Marco in an ivory dinner jacket with a burgundy pocket square, white shirt, black bow tie, dark tailored trousers and polished black shoes, a steel watch on his left wrist. Short dark hair combed back, a neat short beard. 4 views.

Output —

A photographic character reference sheet of a man Marco in four views on one continuous seamless plain white background with bright, even, shadowless high-key studio lighting, free of borders, seams, dividing lines, text and labels. From left to right the sheet shows a large portrait of him facing the viewer, then his full figure facing the viewer, then his full figure in true side profile, then his full figure from behind. The portrait fills the left two fifths of the picture and each full figure fills one fifth. The full figures stand at the same scale, the tops of their heads level and their feet on a common floor line. He has short dark hair combed back and a neat short beard. In every view he wears the same closed ivory dinner jacket with a burgundy pocket square, a white shirt, a black bow tie, dark tailored trousers, polished black shoes and a steel watch on one wrist only. First view, the portrait on the left: a tight head-and-chest portrait taken directly from the front, framed from just above the top of his head to directly beneath his pectoral muscles, his head about two fifths of the height of the picture, both shoulders whole inside the view. His face is centred and both eyes meet the lens, his gaze relaxed and attentive, his jaw at ease. His dark hair is combed back from the forehead and the edge of his short beard is clean along the cheeks. The black bow tie sits straight on the white collar, and the burgundy pocket square shows on the ivory jacket at the right side of the picture. Second view: his full figure from the front, facing the viewer exactly as in the portrait. His nose, chest, both knees and the toes of both feet point straight at the viewer. Both eyes, both cheeks and both shoulders are seen equally. The closed ivory jacket, white shirt, black bow tie, dark trousers and both black shoes are seen from the front, his hair combed back, his beard short, the steel watch below the cuff at the right side of the picture. A little more of his weight rests on his right leg, his left knee soft, his feet a little apart and side by side. His arms hang easily, fingers gently curved. Third view: his full figure in true side profile, the only figure turned to the side, facing the left edge of the picture. One eye, one shoulder and one arm are seen. The ivory jacket follows the depth of his chest and the line of his back, the dark trousers fall straight to the black shoe, and the steel watch shows on the near wrist. Fourth view, on the right: his full figure from behind, his back to the viewer, his face hidden. His dark hair ends neatly above the white collar. The back of the ivory jacket lies smooth across his shoulders over the dark trousers, the steel watch on the wrist at the left side of the picture, both black heels side by side. Each full figure stands whole with clear space above his head and below his feet. Sharp focus, clean crisp detail, true colour.
