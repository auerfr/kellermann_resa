/* Confort du déclarant : sujets en un toucher, brouillon conservé 24 h sur l'appareil,
   coordonnées mémorisées si la personne le demande. Rien n'est envoyé ailleurs qu'au site. */
(function () {
  "use strict";
  var form = document.getElementById("form-signalement");
  if (!form) { return; }
  var sujet = document.getElementById("id_sujet");
  var description = document.getElementById("id_description");

  // Sujets fréquents : remplissent le sujet (sans écraser un texte tapé) et laissent le curseur
  // juste après, pour pouvoir le compléter (demande de Gaétan, 2e recette).
  var dernierChoix = "";
  Array.prototype.forEach.call(document.querySelectorAll(".sig-sujet"), function (b) {
    b.addEventListener("click", function () {
      var actuel = sujet.value.trim();
      if (!actuel || actuel === dernierChoix) {
        dernierChoix = b.getAttribute("data-sujet");
        sujet.value = dernierChoix + " ";
        sujet.dispatchEvent(new Event("input", { bubbles: true }));
        // Seule la pastille qui a réellement rempli le sujet apparaît sélectionnée.
        Array.prototype.forEach.call(document.querySelectorAll(".sig-sujet"), function (x) {
          x.classList.toggle("actif", x === b);
        });
      }
      sujet.focus({ preventScroll: true });
      var fin = sujet.value.length;
      try { sujet.setSelectionRange(fin, fin); } catch (e) { /* navigateurs anciens */ }
    });
  });

  var stockage;
  try { stockage = window.localStorage; stockage.setItem("sig-test", "1"); stockage.removeItem("sig-test"); }
  catch (e) { return; }  // navigation privée stricte : pas de brouillon

  var CLE_BROUILLON = "sig-brouillon", CLE_CONTACT = "sig-contact", DUREE = 24 * 3600 * 1000;
  var CHAMPS = ["sujet", "lieu", "description", "contact_nom", "contact_tel", "contact_mail"];
  var CONTACT = ["contact_nom", "contact_tel", "contact_mail"];
  var memoriser = document.getElementById("memoriser-contact");
  if (memoriser) { memoriser.closest(".sig-memoriser").classList.remove("d-none"); }

  function lire(cle) { try { return JSON.parse(stockage.getItem(cle) || "null"); } catch (e) { return null; } }
  function champ(nom) { return form.elements[nom]; }

  // Coordonnées mémorisées : préremplies si les champs sont vides.
  var contact = lire(CLE_CONTACT);
  if (contact && memoriser) {
    memoriser.checked = true;
    CONTACT.forEach(function (n) { if (champ(n) && !champ(n).value && contact[n]) { champ(n).value = contact[n]; } });
  }

  // Brouillon : restauré seulement si la page arrive vide (pas après un renvoi du serveur).
  var brouillon = lire(CLE_BROUILLON);
  var pageVierge = ["sujet", "lieu", "description"].every(function (n) { return !champ(n) || !champ(n).value; });
  if (brouillon && brouillon.v && Date.now() - brouillon.t < DUREE && pageVierge) {
    var restaure = false;
    CHAMPS.forEach(function (n) {
      if (champ(n) && !champ(n).value && brouillon.v[n]) { champ(n).value = brouillon.v[n]; restaure = restaure || CONTACT.indexOf(n) < 0; }
    });
    if (brouillon.v.zone !== undefined) {
      var r = form.querySelector('input[name="zone"][value="' + brouillon.v.zone + '"]');
      if (r && !form.querySelector('input[name="zone"]:checked')) { r.checked = true; r.dispatchEvent(new Event("change", { bubbles: true })); }
    }
    if (brouillon.v.lieu_liste && champ("lieu_liste")) {
      champ("lieu_liste").value = brouillon.v.lieu_liste;
      champ("lieu_liste").dispatchEvent(new Event("change", { bubbles: true }));
    }
    if (restaure) { document.getElementById("brouillon-restaure").classList.remove("d-none"); }
  } else if (brouillon) {
    stockage.removeItem(CLE_BROUILLON);
  }

  function enregistrer(e) {
    if (e && e.target === memoriser) { return; }
    var v = {};
    CHAMPS.forEach(function (n) { if (champ(n)) { v[n] = champ(n).value; } });
    var z = form.querySelector('input[name="zone"]:checked');
    if (z) { v.zone = z.value; }
    if (champ("lieu_liste")) { v.lieu_liste = champ("lieu_liste").value; }
    // Pas de brouillon tant que rien n'est décrit (les coordonnées seules ne sont pas gardées ainsi).
    if (v.sujet || v.lieu || v.description) {
      stockage.setItem(CLE_BROUILLON, JSON.stringify({ t: Date.now(), v: v }));
    } else {
      stockage.removeItem(CLE_BROUILLON);
    }
    if (memoriser && memoriser.checked) {
      var c = {};
      CONTACT.forEach(function (n) { c[n] = champ(n).value; });
      stockage.setItem(CLE_CONTACT, JSON.stringify(c));
    }
  }
  form.addEventListener("input", enregistrer);
  form.addEventListener("change", function (e) {
    if (e.target === memoriser) {
      if (!memoriser.checked) {
        stockage.removeItem(CLE_CONTACT);
        var b = lire(CLE_BROUILLON);
        if (b && b.v) { CONTACT.forEach(function (n) { delete b.v[n]; }); stockage.setItem(CLE_BROUILLON, JSON.stringify(b)); }
      } else {
        enregistrer();
      }
      return;
    }
    enregistrer(e);
  });

  document.getElementById("effacer-brouillon").addEventListener("click", function () {
    stockage.removeItem(CLE_BROUILLON);
    window.location.reload();
  });

  // Appelé par l'envoi réussi : le brouillon n'a plus lieu d'être.
  window.sigBrouillonEnvoye = function () { stockage.removeItem(CLE_BROUILLON); };
})();

/* Choix du lieu : la liste ne montre que les lieux de la zone cochée (et ceux « toutes zones »).
   Sans JS, la liste complète reste groupée par zone. */
(function () {
  "use strict";
  var select = document.getElementById("id_lieu_liste");
  var bloc = document.getElementById("bloc-lieu-liste");
  var label = document.getElementById("label-lieu");
  if (!select || !bloc || !label) { return; }
  var tous = Array.prototype.map.call(select.querySelectorAll("option[data-zone]"), function (o) {
    return { valeur: o.value, texte: o.textContent, zone: o.getAttribute("data-zone") };
  });
  var radios = document.querySelectorAll('input[name="zone"]');

  function zoneCochee() {
    for (var i = 0; i < radios.length; i++) { if (radios[i].checked) { return radios[i].value; } }
    return null;  // rien de coché : tous les lieux
  }

  function majLibelle() {
    var precis = select.value && select.value !== "autre" && !bloc.classList.contains("d-none");
    label.textContent = label.getAttribute(precis ? "data-precision" : "data-libre");
  }

  function filtrer() {
    var zone = zoneCochee(), garde = select.value;
    var visibles = tous.filter(function (l) { return zone === null || zone === "" || l.zone === "" || l.zone === zone; });
    select.innerHTML = "";
    select.appendChild(new Option("— Choisir —", ""));
    visibles.forEach(function (l) { select.appendChild(new Option(l.texte, l.valeur)); });
    select.appendChild(new Option("Autre (préciser ci-dessous)", "autre"));
    select.value = garde;
    if (select.value !== garde) { select.value = ""; }
    bloc.classList.toggle("d-none", visibles.length === 0);
    if (visibles.length === 0) { select.value = ""; }
    majLibelle();
  }

  Array.prototype.forEach.call(radios, function (r) { r.addEventListener("change", filtrer); });
  select.addEventListener("change", majLibelle);
  if (tous.length) { filtrer(); }
})();

/* Page publique de dépôt : photos redimensionnées dans le navigateur, envoi sans perte.
   - validation du navigateur (required, minlength, maxlength) AVANT l'envoi, avec retour
     automatique sur le premier champ à corriger (iPhone compris) ;
   - photos : côté le plus long ≤ 1280 px, JPEG 0,75, orientation respectée (EXIF retiré) ;
     une vignette « préparation… » apparaît tout de suite et peut être retirée avant la fin ;
   - envoi avec barre de progression : en cas d'erreur, les saisies et les photos restent dans la page.
   Sans JS, le formulaire s'envoie normalement et le serveur redimensionne. */
(function () {
  "use strict";
  var form = document.getElementById("form-signalement");
  if (!form || !window.FormData || !window.Promise || !window.XMLHttpRequest) { return; }

  var COTE_MAX = 1280, QUALITE = 0.75;
  var max = parseInt(form.getAttribute("data-max-photos"), 10) || 0;
  // Deux entrées : appareil photo (capture, indispensable sur Android 14+) et galerie.
  var entrees = Array.prototype.slice.call(document.querySelectorAll(".sig-entree-photos"));
  var apercus = document.getElementById("apercu-photos");
  var msgPhotos = document.getElementById("msg-photos");
  var zoneErreurs = document.getElementById("erreurs-envoi");
  var bouton = form.querySelector("button[type=submit]");
  var libelleBouton = bouton.textContent;
  var progression = document.getElementById("progression-envoi");
  // Chaque photo : { blob, url, prete } ; une photo retirée pendant sa préparation n'est jamais ajoutée.
  var photos = [];

  function enPreparation() { return photos.filter(function (p) { return !p.prete; }).length; }

  function decoder(fichier) {
    if (window.createImageBitmap) {
      return createImageBitmap(fichier, { imageOrientation: "from-image" }).catch(function () {
        return decoderImg(fichier);
      });
    }
    return decoderImg(fichier);
  }

  function decoderImg(fichier) {
    // Les navigateurs récents appliquent l'orientation EXIF aux <img> dessinées dans un canvas.
    return new Promise(function (ok, ko) {
      var url = URL.createObjectURL(fichier);
      var img = new Image();
      img.onload = function () { URL.revokeObjectURL(url); ok(img); };
      img.onerror = function () { URL.revokeObjectURL(url); ko(new Error("illisible")); };
      img.src = url;
    });
  }

  function redimensionner(fichier) {
    return decoder(fichier).then(function (source) {
      var l = source.naturalWidth || source.width, h = source.naturalHeight || source.height;
      var r = Math.min(1, COTE_MAX / Math.max(l, h));
      var canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(l * r));
      canvas.height = Math.max(1, Math.round(h * r));
      var ctx = canvas.getContext("2d");
      ctx.fillStyle = "#fff";
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(source, 0, 0, canvas.width, canvas.height);
      if (source.close) { source.close(); }
      return new Promise(function (ok, ko) {
        canvas.toBlob(function (blob) { blob ? ok(blob) : ko(new Error("encodage")); }, "image/jpeg", QUALITE);
      });
    });
  }

  function retirer(p) {
    var i = photos.indexOf(p);
    if (i >= 0) { photos.splice(i, 1); }
    if (p.url) { URL.revokeObjectURL(p.url); }
    msgPhotos.textContent = "";
    majApercus();
  }

  function majApercus() {
    apercus.innerHTML = "";
    photos.forEach(function (p, i) {
      var div = document.createElement("div");
      div.className = "sig-apercu" + (p.prete ? "" : " sig-prep");
      if (p.prete) {
        var img = document.createElement("img");
        img.src = p.url;
        img.alt = "Photo " + (i + 1);
        div.appendChild(img);
      } else {
        div.appendChild(document.createTextNode("préparation…"));
      }
      var suppr = document.createElement("button");
      suppr.type = "button";
      suppr.setAttribute("aria-label", "Retirer la photo " + (i + 1));
      suppr.textContent = "×";
      suppr.addEventListener("click", function () { retirer(p); });
      div.appendChild(suppr);
      apercus.appendChild(div);
    });
    entrees.forEach(function (e) { e.disabled = photos.length >= max; });
  }

  entrees.forEach(function (input) { input.addEventListener("change", function () {
    var fichiers = Array.prototype.slice.call(input.files || []);
    input.value = "";  // les photos préparées sont envoyées à part
    msgPhotos.textContent = "";
    var place = Math.max(max - photos.length, 0);
    if (fichiers.length > place) {
      msgPhotos.textContent = max + " photos maximum : " + (fichiers.length - place) +
        " photo(s) n'ont pas été ajoutée(s).";
      fichiers = fichiers.slice(0, place);
    }
    fichiers.forEach(function (f) {
      var p = { blob: null, url: null, prete: false };
      photos.push(p);
      redimensionner(f).then(function (blob) {
        if (photos.indexOf(p) < 0) { return; }  // retirée pendant la préparation
        p.blob = blob;
        p.url = URL.createObjectURL(blob);
        p.prete = true;
      }).catch(function () {
        if (photos.indexOf(p) >= 0) { photos.splice(photos.indexOf(p), 1); }
        msgPhotos.textContent = "La photo « " + f.name + " » n'a pas pu être lue (format non pris en charge, " +
          "par exemple HEIC). Choisissez une photo JPEG ou prenez-la depuis cette page.";
      }).then(majApercus);
    });
    majApercus();
  }); });

  function afficherErreurs(data) {
    var lignes = (data.erreurs || []).slice();
    Array.prototype.forEach.call(form.querySelectorAll(".sig-erreur"), function (el) { el.textContent = ""; });
    Object.keys(data.champs || {}).forEach(function (champ) {
      var el = form.querySelector('.sig-erreur[data-champ="' + champ + '"]');
      if (el) { el.textContent = data.champs[champ].join(" "); }
    });
    if (data.champs && Object.keys(data.champs).length) { lignes.push("Merci de corriger les champs signalés ci-dessous."); }
    zoneErreurs.innerHTML = "";
    lignes.forEach(function (t) { var d = document.createElement("div"); d.textContent = t; zoneErreurs.appendChild(d); });
    zoneErreurs.classList.toggle("d-none", lignes.length === 0);
    if (lignes.length) { zoneErreurs.focus(); zoneErreurs.scrollIntoView({ behavior: "smooth", block: "center" }); }
  }

  function erreurReseau() {
    afficherErreurs({ erreurs: ["L'envoi a échoué (connexion interrompue ?). Vos saisies et vos photos sont conservées : réessayez."] });
  }

  // Champ invalide : message sous le champ, défilement et curseur dessus (l'iPhone ne le fait pas seul).
  function signalerChampInvalide() {
    var champ = form.querySelector(":invalid:not(fieldset)");
    if (!champ) { return; }
    var zone = form.querySelector('.sig-erreur[data-champ="' + champ.name + '"]');
    if (zone) { zone.textContent = champ.validationMessage || "Merci de compléter ce champ."; }
    champ.scrollIntoView({ behavior: "smooth", block: "center" });
    champ.focus({ preventScroll: true });
    if (form.reportValidity) { form.reportValidity(); }
  }
  form.addEventListener("input", function (e) {
    var zone = e.target.name && form.querySelector('.sig-erreur[data-champ="' + e.target.name + '"]');
    if (zone && e.target.checkValidity && e.target.checkValidity()) { zone.textContent = ""; }
  });

  function finEnvoi() {
    bouton.disabled = false;
    bouton.textContent = libelleBouton;
    if (progression) { progression.classList.add("d-none"); }
  }

  function majProgression(pourcent, texte) {
    bouton.textContent = texte;
    if (!progression) { return; }
    progression.classList.remove("d-none");
    progression.firstElementChild.style.width = pourcent + "%";
    progression.setAttribute("aria-valuenow", String(pourcent));
  }

  form.addEventListener("submit", function (e) {
    e.preventDefault();
    if (!form.checkValidity()) { signalerChampInvalide(); return; }
    if (enPreparation() > 0) {
      msgPhotos.textContent = "Préparation des photos en cours… réessayez dans un instant.";
      return;
    }
    var donnees = new FormData(form);
    donnees.delete("photos");
    photos.forEach(function (p, i) { donnees.append("photos", p.blob, "photo-" + (i + 1) + ".jpg"); });
    bouton.disabled = true;
    majProgression(0, "Envoi en cours…");

    var xhr = new XMLHttpRequest();
    xhr.open("POST", window.location.href);
    xhr.setRequestHeader("X-Requested-With", "fetch");
    xhr.upload.addEventListener("progress", function (ev) {
      if (!ev.lengthComputable) { return; }
      var pc = Math.round(ev.loaded * 100 / ev.total);
      majProgression(pc, pc < 100 ? "Envoi en cours… " + pc + " %" : "Enregistrement…");
    });
    xhr.onload = function () {
      var data;
      try { data = JSON.parse(xhr.responseText); } catch (err) { erreurReseau(); finEnvoi(); return; }
      if (data.ok) {
        if (window.sigBrouillonEnvoye) { window.sigBrouillonEnvoye(); }
        window.location.href = data.redirect; return;
      }
      afficherErreurs(data);
      finEnvoi();
    };
    xhr.onerror = xhr.ontimeout = function () { erreurReseau(); finEnvoi(); };
    xhr.send(donnees);
  });
})();
