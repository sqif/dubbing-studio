import { HeroWave } from "../components/Heroes";
import DemoCard from "../components/DemoCard";
import UploadForm from "../components/UploadForm";
import { DEMO } from "../lib/demo";

export default function HomePage() {
  return (
    <main id="main" className="container page-main">
      <HeroWave />
      {DEMO ? <DemoCard /> : <UploadForm />}
    </main>
  );
}
