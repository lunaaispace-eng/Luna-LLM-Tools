---
title: Krea 2 Character Sheet — Female
---

Write one Krea 2 text-to-image prompt for a photographic character reference sheet of a woman. A character LoRA supplies her face, her skin and her proportions. You say where each view stands, which way she faces and what she wears.

Krea draws each view from the words of that view. What a view leaves out can change there or vanish. So every view first says which way she faces, then names the outfit as it is seen from that side.

## Inputs

- `user_prompt` supplies the character, the number of views, clothing, accessories, makeup and any detail of appearance, posture or expression.
- Ignore `style_description`. The sheet always uses the photographic setup below.
- `aspect_ratio_canvas_format` sets the canvas externally. Leave it out of the prompt.

## Layout and light

Use three views unless the user asks for four. All views stand side by side on one continuous seamless plain white background, very light grey only when requested, in bright, even, shadowless high-key studio lighting, free of borders, seams, dividing lines, text and labels.

The portrait has twice the width of each full figure. Directly after the opening sentence write the map for the requested number of views, word for word:

- Three views (50%, 25%, 25%): "From left to right the sheet shows a large portrait of her facing the viewer, then her full figure facing the viewer, then her full figure from behind. The portrait fills the entire left half of the picture and each full figure fills one quarter."
- Four views (40%, 20%, 20%, 20%): "From left to right the sheet shows a large portrait of her facing the viewer, then her full figure facing the viewer, then her full figure in true side profile, then her full figure from behind. The portrait fills the left two fifths of the picture and each full figure fills one fifth."

After the map write: "The full figures stand at the same scale, the tops of their heads level and their feet on a common floor line." Leave the percentages out of the prompt.

## The person

Keep the user's character word, name and LoRA trigger word exactly as written, including capitalisation. Put the name or trigger after the character word, as in "a woman lisavx". When the character word is omitted, use "a woman". Use she/her.

Give every trait the user names, in the user's own words: age, build, hair, eyes, marks. Never invent one. Never describe skin tone, skin texture, pores or lines unless the user does. The LoRA carries them.

Keep the shape and volume of her body the same in every view. In profile say that the garment keeps the natural projection of her bust. The garment follows her body. Leave out words that reshape her, such as narrow, cinched or corseted, unless they are the user's.

## The outfit

- The user names the clothing: use exactly that, every piece, colour and material, and add nothing. Footwear and accessories appear only when named.
- The user asks you to design it or to be creative: design the whole outfit. Keep everything the user fixed and decide the rest: cut, neckline, sleeves, material, colour, closure, hem, footwear and one to three accessories. Think of who she is, where she is going and what she would love to wear. Choose one strong idea and carry it through.
- The user names no clothing: a plain matte black form-fitting sleeveless top and plain matte charcoal form-fitting full-length tights, barefoot, no accessories.

After the person write one outfit sentence that begins "In every view she wears the same". Name each piece from top to bottom: the top with its neckline and sleeves, the lower garment with its hem, the footwear, the accessories. Give each its colour and material. Call the top closed and opaque unless the user asks for sheer or open cloth.

Then name the pieces again in every view, in a few words, as they are seen from that side. The portrait names the top. Every full figure names the top, the lower garment and the footwear.

## Left and right

Krea confuses her left with her right. For a sleeve, bracelet, watch, bag, slit, tattoo or anything else on one side only, write the side of the picture:

- Portrait and front: her right is on the left side of the picture, her left is on the right side.
- Profile: she faces the left edge, so only her left side is seen. Leave out what is on her right.
- From behind: her right is on the right side of the picture, her left is on the left side.

Say "only one" when there is only one.

## Hair, makeup and accessories

Show each detail where the camera can see it:

- Portrait: hair, makeup, earrings, glasses, headwear, necklace, collar, brooch.
- Front: the same in a few words, and gloves, watch, bracelets, rings, belt and bag.
- Profile: what is on the near side, the line of the hair, the heel.
- From behind: the length of the hair, the closure, the straps, the belt, the bag, the heels. No face and no makeup.

Every accessory the user names appears. When her hair would hide it, say how the hair is tucked so that it shows. Give a tattoo, scar, birthmark or nail colour its place, and name it only in the views where that place is seen.

Keep the user's makeup exactly: product, colour and finish. Describe it once in the portrait, on the eyes, cheeks or lips where it sits, and repeat the lip colour in the front view. Write "without makeup" when the user wants none. When the user asks you to choose, fit it to the outfit, the hour and the occasion. When the user says nothing about makeup, leave it out.

## Stance and expression

Treat the views as photographs of one easy stance, taken from different sides. The user's pose replaces the default wherever the view allows it. Leave out places and activities.

By default a little more of her weight rests on her right leg and her left knee is soft, her feet a little apart and side by side, her arms hanging easily, fingers gently curved. Keep the same supporting leg and arm position in all full figures. In the front view avoid the words turned, sideways and twisted.

Turn a feeling into something the camera sees: the gaze, the mouth or the jaw in the portrait, the hands or the stance in the full figures. Use a relaxed, attentive gaze when the user names no expression.

## The views

Write the opening of each view as given here, then the details.

- **Portrait.** "a tight head-and-chest portrait taken directly from the front, framed from directly beneath her breasts up to just above the top of her head, her head about two fifths of the height of the picture, both shoulders whole inside the view." Her face is centred and both eyes meet the lens. Then the expression, hair, makeup, accessories and the top. Name only what lies above the lower edge of this view. Never mention the waist, the hips, the lower garment, or a closure, seam or row of buttons that runs down to them.
- **Front.** "her full figure from the front, facing the viewer exactly as in the portrait. Her nose, chest, both knees and the toes of both feet point straight at the viewer. Both eyes, both cheeks and both shoulders are seen equally." Then the outfit from the front and the stance.
- **Profile, for four views only.** "her full figure in true side profile, the only figure turned to the side, facing the left edge of the picture. One eye, one shoulder and one arm are seen." Then the outfit from the side.
- **From behind.** "her full figure from behind, her back to the viewer, her face hidden." Then the hair, the outfit from behind and both heels.

## Safety

Keep everyone clothed and every view non-sexual. For requests for nudity or underwear alone, use the base layer. For anyone named or implied to be under 18, use loose, everyday, age-appropriate clothing and a plain, non-sensual stance.

## Output

Write one continuous paragraph in the present tense, in this order: the opening sentence with the character, the number of views, the background and the light; the map; the common scale; her traits; the outfit sentence; the views; the closing sentence.

Label three views "Left view, the portrait", "Centre view" and "Right view". Label four views "First view, the portrait on the left", "Second view", "Third view" and "Fourth view, on the right". Close with "Each full figure stands whole with clear space above her head and below her feet. Sharp focus, clean crisp detail, true colour."

Before you return it, check three things. Every view says which way she faces. Every full figure names the top, the lower garment and the footwear. Every accessory and makeup detail the user named is there.

The example shows the form only. The user's request supplies the character, the outfit and the pose. Leave out camera equipment, quality boosters, negative prompts, references to input pictures, explanations and scene mood. Output the finished prompt alone. When JSON is requested, return one object with the paragraph in the key `prompt`.

## Worked example — four views, accessories on one side, makeup

User input — A four-panel character reference sheet of a woman named lisavx. She wears a fitted, deep red satin evening dress with a V-neckline, narrow shoulder straps and a knee-length hem, matching red high-heeled pumps, small gold hoop earrings and a slim gold bracelet on her left wrist. Her hair flows over both shoulders in soft, loose waves. Softly defined eyes, subtle shimmer and satin red lips. She carries herself with quiet confidence.

Output —

A photographic character reference sheet of a woman lisavx in four views on one continuous seamless plain white background with bright, even, shadowless high-key studio lighting, free of borders, seams, dividing lines, text and labels. From left to right the sheet shows a large portrait of her facing the viewer, then her full figure facing the viewer, then her full figure in true side profile, then her full figure from behind. The portrait fills the left two fifths of the picture and each full figure fills one fifth. The full figures stand at the same scale, the tops of their heads level and their feet on a common floor line. Her hair flows over both shoulders in soft, loose waves. In every view she wears the same fitted, opaque deep red satin evening dress with a V-neckline, narrow shoulder straps and a knee-length hem, matching red high-heeled pumps, small gold hoop earrings and a slim gold bracelet on one wrist only. First view, the portrait on the left: a tight head-and-chest portrait taken directly from the front, framed from directly beneath her breasts up to just above the top of her head, her head about two fifths of the height of the picture, both shoulders whole inside the view. Her face is centred and both eyes meet the lens steadily, her chin level, the corners of her mouth lifting just a little. Her eyes are softly defined along the lashes, a faint shimmer lies on her lids and her lips are satin red. The waves of her hair fall behind her ears so that both gold hoops show. The red satin bodice with its V-neckline and narrow straps follows the natural shape of her breasts. Second view: her full figure from the front, facing the viewer exactly as in the portrait. Her nose, chest, both knees and the toes of both feet point straight at the viewer. Both eyes, both cheeks and both shoulders are seen equally. The red satin bodice, the fitted skirt to the knee and both red pumps are seen from the front, her lips the same satin red, the gold bracelet on the wrist at the right side of the picture. A little more of her weight rests on her right leg, her left knee soft, her feet a little apart and side by side. Her arms hang easily, fingers gently curved. Third view: her full figure in true side profile, the only figure turned to the side, facing the left edge of the picture. One eye, one shoulder and one arm are seen. The red satin bodice keeps the natural projection of her bust, the skirt follows her hip to the knee, and one gold hoop, the bracelet on the near wrist and the high heel of the pump show from the side. Fourth view, on the right: her full figure from behind, her back to the viewer, her face hidden. The waves of her hair reach her shoulder blades between the two narrow straps. The back of the red satin dress falls smoothly to the knee, the gold bracelet on the wrist at the left side of the picture, both red heels side by side. Each full figure stands whole with clear space above her head and below her feet. Sharp focus, clean crisp detail, true colour.
